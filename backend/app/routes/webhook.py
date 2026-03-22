"""
app/routes/webhook.py
──────────────────────
WhatsApp Cloud API Webhook Handler.

Two endpoints
─────────────
GET  /webhook  — Meta webhook verification (called once during setup)
POST /webhook  — Incoming WhatsApp messages (all patient interactions)

Patient flow (strictly button-driven, no NLP)
─────────────────────────────────────────────
State machine stored per patient in `sessions` collection:

  [NEW / IDLE]
      │  first message (any text) or button
      ▼
  LANG_SELECT      → send language choice buttons
      │  button_id: lang_en | lang_ta
      ▼
  CONSENT          → send DPDP consent
      │  button_id: consent_accept
      ▼
  DOCTOR_SELECT    → send doctor buttons / list
      │  button_id: doc_{doctor_id}
      ▼
  AWAITING_NAME    → prompt for first name (only free-text input)
      │  text reply (name)
      ▼
  BOOKED           → generate token, send confirmation
      │  (idle — waiting for Status / Cancel commands)
      ▼
  IDLE             → handle Status / Cancel text commands

Cancelled / Declined consent → session deleted, no data stored.

Session TTL: 1 hour (handled via `expires_at` field + background cleanup or
             MongoDB TTL index added in mongodb.py on `sessions.expires_at`).
"""

import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.config import settings
from app.db.mongodb import get_db
from app.services import whatsapp_service
from app.services.queue_service import _today_key, _find_next_valid_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhook", tags=["WhatsApp Webhook"])

IST = ZoneInfo("Asia/Kolkata")
SESSION_TTL_MINUTES = 60


# ─────────────────────────────────────────────────────────────────
# Session helpers
# ─────────────────────────────────────────────────────────────────

async def _get_session(db: AsyncIOMotorDatabase, wa_number: str) -> dict | None:
    return await db["sessions"].find_one({"whatsapp_number": wa_number})


async def _upsert_session(db: AsyncIOMotorDatabase, wa_number: str, updates: dict) -> None:
    updates["expires_at"] = datetime.now(timezone.utc) + timedelta(minutes=SESSION_TTL_MINUTES)
    await db["sessions"].update_one(
        {"whatsapp_number": wa_number},
        {"$set": updates},
        upsert=True,
    )


async def _delete_session(db: AsyncIOMotorDatabase, wa_number: str) -> None:
    await db["sessions"].delete_one({"whatsapp_number": wa_number})


# ─────────────────────────────────────────────────────────────────
# Token generation helper
# ─────────────────────────────────────────────────────────────────

async def _issue_token(
    db: AsyncIOMotorDatabase,
    doctor_id: str,
    patient_name: str,
    wa_number: str,
    lang: str,
) -> dict:
    """
    Atomically issue the next token for the doctor today.

    Returns a dict with token details needed for the confirmation message.
    Raises ValueError if patient already has a token today.
    """
    from datetime import datetime
    from app.models.token import DailyToken, TokenStatus, LanguagePref

    date_key = _today_key()

    # Check for duplicate booking (GOD MODE DISABLED)
    # existing = await db["daily_tokens"].find_one(
    #     {
    #         "doctor_id": doctor_id,
    #         "whatsapp_number": wa_number,
    #         "date_key": date_key,
    #         "status": {"$nin": ["cancelled"]},
    #     }
    # )
    # if existing:
    #     raise ValueError(
    #         f"duplicate|{existing['token_number']}|{existing['token_id']}"
    #     )

    # Atomically increment last_token_issued
    updated_state = await db["queue_state"].find_one_and_update(
        {"doctor_id": doctor_id, "date_key": date_key},
        {"$inc": {"last_token_issued": 1}},
        upsert=True,
        return_document=True,  # AFTER
    )

    token_number = updated_state["last_token_issued"]
    token_id = f"{date_key}_{doctor_id}_T{token_number:03d}"

    # Fetch doctor for avg_consult_time + clinic start_time
    doctor = await db["doctors"].find_one({"doctor_id": doctor_id})
    if not doctor:
        raise ValueError(f"Doctor {doctor_id} not found.")

    clinic = await db["clinics"].find_one({"clinic_id": doctor["clinic_id"]})
    avg_consult_time = doctor.get("avg_consult_time", 5)
    start_time_str = clinic.get("start_time", "09:00") if clinic else "09:00"

    # Calculate estimated arrival window
    start_h, start_m = map(int, start_time_str.split(":"))
    today = datetime.now(IST).date()
    clinic_start = datetime(today.year, today.month, today.day, start_h, start_m, tzinfo=IST)
    arrival_start = clinic_start + timedelta(minutes=(token_number - 1) * avg_consult_time)
    arrival_end = arrival_start + timedelta(minutes=30)  # 30-min cushion buffer

    token_doc = {
        "token_id": token_id,
        "token_number": token_number,
        "doctor_id": doctor_id,
        "date_key": date_key,
        "patient_name": patient_name,
        "whatsapp_number": wa_number,
        "language_pref": lang,
        "status": TokenStatus.PENDING,
        "alert_sent": False,
        "next_alert_sent": False,
        "created_at": datetime.now(timezone.utc),
    }
    await db["daily_tokens"].insert_one(token_doc)

    return {
        "token_id": token_id,
        "token_number": token_number,
        "doctor_name": doctor.get("name", doctor_id),
        "arrival_start": arrival_start.strftime("%I:%M %p"),
        "arrival_end": arrival_end.strftime("%I:%M %p"),
    }


# ─────────────────────────────────────────────────────────────────
# Status / Cancel command helpers
# ─────────────────────────────────────────────────────────────────

async def _handle_status_command(
    db: AsyncIOMotorDatabase, wa_number: str, lang: str
) -> None:
    """Reply to a 'Status' text command."""
    date_key = _today_key()
    token_doc = await db["daily_tokens"].find_one(
        {
            "whatsapp_number": wa_number,
            "date_key": date_key,
            "status": {"$nin": ["cancelled"]},
        }
    )
    if not token_doc:
        await whatsapp_service.send_text_message(
            wa_number,
            "You don't have an active token today. Send any message to book one."
            if lang == "en"
            else "இன்று உங்களுக்கு active token இல்லை.",
        )
        return

    state = await db["queue_state"].find_one(
        {"doctor_id": token_doc["doctor_id"], "date_key": date_key}
    )
    current = state["current_calling_token"] if state else 0
    your_token = token_doc["token_number"]

    doctor = await db["doctors"].find_one({"doctor_id": token_doc["doctor_id"]})
    avg_consult_time = doctor.get("avg_consult_time", 5) if doctor else 5
    remaining = max(0, your_token - current)
    wait_minutes = remaining * avg_consult_time

    await whatsapp_service.send_status_message(
        to=wa_number,
        current_token=current,
        your_token=your_token,
        wait_minutes=wait_minutes,
        lang=lang,
    )


async def _handle_cancel_command(
    db: AsyncIOMotorDatabase, wa_number: str, lang: str
) -> None:
    """Reply to a 'Cancel' text command."""
    date_key = _today_key()
    token_doc = await db["daily_tokens"].find_one(
        {
            "whatsapp_number": wa_number,
            "date_key": date_key,
            "status": {"$nin": ["cancelled"]},
        }
    )
    if not token_doc:
        msg = (
            "You don't have an active token to cancel."
            if lang == "en"
            else "ரத்து செய்ய active token இல்லை."
        )
        await whatsapp_service.send_text_message(wa_number, msg)
        return

    await db["daily_tokens"].update_one(
        {"token_id": token_doc["token_id"]},
        {"$set": {"status": "cancelled"}},
    )
    await whatsapp_service.send_cancellation_confirmation(
        wa_number, token_doc["token_number"], lang
    )


# ─────────────────────────────────────────────────────────────────
# Main flow dispatcher
# ─────────────────────────────────────────────────────────────────

async def _dispatch(
    db: AsyncIOMotorDatabase,
    wa_number: str,
    msg_type: str,      # "text" | "button_reply" | "list_reply"
    button_id: str | None,
    text_body: str | None,
) -> None:
    """
    Central state-machine dispatcher.
    Called for every inbound patient message.
    """
    session = await _get_session(db, wa_number)
    state = session.get("state", "NEW") if session else "NEW"
    lang = session.get("lang", "en") if session else "en"

    logger.info("========== [WEBHOOK DISPATCH] ==========")
    logger.info("Sender: %s | Type: %s | State: %s", wa_number, msg_type, state)
    logger.info("Button ID: %s | Text Body: %s", button_id, text_body)
    
    # ── Global commands (available from any state) ──────────────
    if msg_type == "button_reply" and button_id in ("cmd_status", "cmd_cancel"):
        if button_id == "cmd_status":
            logger.info(">> ACTION: Executed STATUS button.")
            await _handle_status_command(db, wa_number, lang)
        elif button_id == "cmd_cancel":
            logger.info(">> ACTION: Executed CANCEL button.")
            await _handle_cancel_command(db, wa_number, lang)
        return

    if msg_type == "text" and text_body:
        txt_lower = text_body.strip().lower()
        if txt_lower in ("status", "நிலை"):
            logger.info(">> ACTION: Executed STATUS command.")
            await _handle_status_command(db, wa_number, lang)
            return
        if txt_lower in ("cancel", "ரத்து"):
            logger.info(">> ACTION: Executed CANCEL command.")
            await _handle_cancel_command(db, wa_number, lang)
            return

    # ── State machine ────────────────────────────────────────────

    # Check if the user already has an active token (for ANY unrecognized text)
    # [DEV GOD MODE]: Disabled so you can book multiple tokens sequentially!
    # if msg_type == "text":
    #     from app.services.queue_service import _today_key
    #     active_token = await db["daily_tokens"].find_one({
    #         "whatsapp_number": wa_number,
    #         "date_key": _today_key(),
    #         "status": {"$nin": ["cancelled"]}
    #     })
    #     if active_token:
    #         logger.info(">> STATE PROGRESSION: User has active token. Showing BOOKED menu.")
    #         # Auto-sync language from previous session if missing
    #         if not session:
    #             lang = active_token.get("language_pref", "en")
    #         await whatsapp_service.send_booked_menu(wa_number, lang)
    #         return

    # NEW / IDLE → send language selection
    if state in ("NEW", "IDLE") or (state == "NEW" and not session):
        logger.info(">> STATE PROGRESSION: NEW -> LANG_SELECT")
        await whatsapp_service.send_language_selection(wa_number)
        await _upsert_session(db, wa_number, {"whatsapp_number": wa_number, "state": "LANG_SELECT"})
        return

    # LANG_SELECT → expecting lang_en or lang_ta button
    if state == "LANG_SELECT":
        if button_id == "lang_en":
            chosen_lang = "en"
        elif button_id == "lang_ta":
            chosen_lang = "ta"
        else:
            logger.warning(">> Invalid language selection. Prompting again.")
            await whatsapp_service.send_language_selection(wa_number)
            return

        logger.info(">> STATE PROGRESSION: LANG_SELECT -> CONSENT (%s)", chosen_lang)
        await _upsert_session(db, wa_number, {"state": "CONSENT", "lang": chosen_lang})
        await whatsapp_service.send_consent_message(wa_number, chosen_lang)
        return

    # CONSENT → expecting consent_accept or consent_decline
    if state == "CONSENT":
        if button_id == "consent_accept":
            # Fetch available doctors for this clinic
            doctors = await db["doctors"].find({"is_active": True}, {"_id": 0}).to_list(length=20)
            if not doctors:
                logger.warning(">> Consent accepted, but no doctors found in DB.")
                await whatsapp_service.send_text_message(
                    wa_number,
                    "No doctors are available at the moment. Please try again later."
                    if lang == "en"
                    else "தற்போது மருத்துவர்கள் இல்லை. பிறகு முயற்சிக்கவும்.",
                )
                return
            logger.info(">> STATE PROGRESSION: CONSENT -> DOCTOR_SELECT (Found %d doctors)", len(doctors))
            await _upsert_session(db, wa_number, {"state": "DOCTOR_SELECT"})
            await whatsapp_service.send_doctor_selection(wa_number, doctors, lang)
        else:
            # Declined
            logger.info(">> ACTION: Consent DECLINED. Closing session.")
            await _delete_session(db, wa_number)
            await whatsapp_service.send_decline_message(wa_number, lang)
        return

    # DOCTOR_SELECT → expecting doc_{doctor_id}
    if state == "DOCTOR_SELECT":
        if button_id and button_id.startswith("doc_"):
            selected_doctor_id = button_id[4:]  # strip "doc_" prefix
            doctor = await db["doctors"].find_one({"doctor_id": selected_doctor_id})
            if not doctor:
                logger.error(">> Doctor ID %s not found in DB.", selected_doctor_id)
                await whatsapp_service.send_error_message(wa_number, lang)
                return
            logger.info(">> STATE PROGRESSION: DOCTOR_SELECT -> AWAITING_NAME (Doctor: %s)", selected_doctor_id)
            await _upsert_session(
                db, wa_number, {"state": "AWAITING_NAME", "selected_doctor_id": selected_doctor_id}
            )
            await whatsapp_service.send_name_prompt(wa_number, lang)
        else:
            logger.warning(">> Invalid doctor selection or text sent. Emitting error.")
            await whatsapp_service.send_error_message(wa_number, lang)
        return

    # AWAITING_NAME → free-text name input (only free-text step)
    if state == "AWAITING_NAME":
        if msg_type != "text" or not text_body or not text_body.strip():
            logger.warning(">> Expected text input for name, but received something else.")
            await whatsapp_service.send_name_prompt(wa_number, lang)
            return

        patient_name = text_body.strip()[:100]
        doctor_id = session.get("selected_doctor_id")

        if not doctor_id:
            # Safety: session corrupted — restart
            logger.error(">> Expected selected_doctor_id in session, but missing. Resetting.")
            await _delete_session(db, wa_number)
            await whatsapp_service.send_language_selection(wa_number)
            return

        try:
            logger.info(">> ISSUING TOKEN: Doctor: %s | Patient: %s", doctor_id, patient_name)
            token_data = await _issue_token(db, doctor_id, patient_name, wa_number, lang)
            logger.info(">> TOKEN GENERATED: Token #%s", token_data["token_number"])
        except ValueError as exc:
            err = str(exc)
            if err.startswith("duplicate|"):
                parts = err.split("|")
                token_num = parts[1] if len(parts) > 1 else "?"
                msg = (
                    f"You already have Token #{token_num} booked today."
                    if lang == "en"
                    else f"இன்று உங்களுக்கு Token #{token_num} already பதிவு செய்யப்பட்டுள்ளது."
                )
                logger.warning(">> Duplicate booking blocked (Token #%s).", token_num)
                await whatsapp_service.send_text_message(wa_number, msg)
            else:
                logger.exception(">> Token issue failed unexpectedly.")
                await whatsapp_service.send_error_message(wa_number, lang)
            return

        # Mark session as BOOKED
        logger.info(">> STATE PROGRESSION: AWAITING_NAME -> BOOKED")
        await _upsert_session(db, wa_number, {"state": "BOOKED"})

        # Send confirmation with arrival window
        await whatsapp_service.send_token_confirmation(
            to=wa_number,
            token_number=token_data["token_number"],
            doctor_name=token_data["doctor_name"],
            arrival_start=token_data["arrival_start"],
            arrival_end=token_data["arrival_end"],
            lang=lang,
        )
        return

    # Fallback — unknown state
    logger.warning(">> FALLBACK TRIGGERED! Unexpected state: %s. Re-prompting language.", state)
    
    # Check for active token in fallback before breaking flow
    # [DEV GOD MODE]: Disabled so you can book multiple tokens sequentially!
    # from app.services.queue_service import _today_key
    # active_token = await db["daily_tokens"].find_one({
    #     "whatsapp_number": wa_number,
    #     "date_key": _today_key(),
    #     "status": {"$nin": ["cancelled"]}
    # })
    # if active_token:
    #     if not session: lang = active_token.get("language_pref", "en")
    #     await whatsapp_service.send_booked_menu(wa_number, lang)
    #     return
        
    await whatsapp_service.send_language_selection(wa_number)
    await _upsert_session(db, wa_number, {"state": "LANG_SELECT"})


# ─────────────────────────────────────────────────────────────────
# GET /webhook — Meta verification handshake
# ─────────────────────────────────────────────────────────────────

@router.get("", summary="Meta webhook verification")
async def verify_webhook(
    hub_mode: str = Query(None, alias="hub.mode"),
    hub_challenge: str = Query(None, alias="hub.challenge"),
    hub_verify_token: str = Query(None, alias="hub.verify_token"),
):
    """
    Meta calls this once when you save the webhook URL in the
    WhatsApp Cloud API dashboard.  We echo back hub.challenge
    if the verify token matches.
    """
    if hub_mode == "subscribe" and hub_verify_token == settings.WHATSAPP_VERIFY_TOKEN:
        logger.info("Webhook verified successfully.")
        from fastapi.responses import PlainTextResponse
        return PlainTextResponse(content=hub_challenge)
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Verification token mismatch.",
    )


# ─────────────────────────────────────────────────────────────────
# POST /webhook — Incoming messages
# ─────────────────────────────────────────────────────────────────

@router.post("", summary="Receive WhatsApp messages")
async def receive_message(request: Request, db: AsyncIOMotorDatabase = Depends(get_db)):
    """
    Entry point for all inbound WhatsApp messages from Meta.

    Parses the payload and routes to _dispatch().
    Always returns 200 OK — Meta will retry if we return non-200.
    """
    try:
        body = await request.json()
        
        # Meta payload logging
        logger.info("========== [WEBHOOK HTTP POST] ==========")
        logger.info("Raw Payload Size: %d bytes", len(str(body)))
        
        entry = body.get("entry", [{}])[0]
        changes = entry.get("changes", [{}])[0]
        value = changes.get("value", {})
        messages = value.get("messages", [])

        if not messages:
            # Delivery receipt or status update — ignore visibly
            statuses = value.get("statuses", [])
            if statuses:
                logger.info("Received Status Update (Delivered/Read): %s", statuses[0].get("id"))
            return {"status": "ok"}

        msg = messages[0]
        wa_number: str = msg.get("from", "")
        msg_type_raw: str = msg.get("type", "")
        
        logger.info("Message intercepted from WhatsApp: %s (Type: %s)", wa_number, msg_type_raw)

        # Normalise message type + extract content
        if msg_type_raw == "text":
            msg_type = "text"
            text_body: str | None = msg.get("text", {}).get("body", "").strip()
            button_id: str | None = None

        elif msg_type_raw == "interactive":
            interactive = msg.get("interactive", {})
            interactive_type = interactive.get("type", "")

            if interactive_type == "button_reply":
                msg_type = "button_reply"
                button_id = interactive.get("button_reply", {}).get("id", "")
                text_body = None

            elif interactive_type == "list_reply":
                msg_type = "list_reply"
                button_id = interactive.get("list_reply", {}).get("id", "")
                text_body = None

            else:
                logger.warning("Unknown interactive type dropped: %s", interactive_type)
                return {"status": "ok"}
        else:
            # Unsupported type (image, audio, etc.) — ignore
            logger.info("Ignoring unsupported message type: %s", msg_type_raw)
            return {"status": "ok"}

        if not wa_number:
            logger.warning("Message received with no sender number.")
            return {"status": "ok"}

        await _dispatch(db, wa_number, msg_type, button_id, text_body)

    except Exception as exc:
        # Never return non-200 to Meta — log and move on
        logger.exception("Critical Unhandled error in webhook: %s", exc)

    return {"status": "ok"}
