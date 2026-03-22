"""
app/routes/patient.py
──────────────────────
REST API endpoints for patient interactions (non-WhatsApp path).

These endpoints mirror the WhatsApp flow but via HTTP — useful for:
  • Admin tools / clinic staff to manually book tokens
  • Direct API testing during development

Endpoints
─────────
POST /patient/book    — Book a token (returns token + arrival window)
POST /patient/status  — Check queue status for a WhatsApp number
POST /patient/cancel  — Cancel an existing active token
"""

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.db.mongodb import get_db
from app.models.token import TokenStatus
from app.schemas.token_schema import (
    BookTokenRequest,
    BookTokenResponse,
    TokenStatusRequest,
    TokenStatusResponse,
    CancelTokenRequest,
    CancelTokenResponse,
)
from app.utils.helpers import (
    today_key,
    build_token_id,
    calc_arrival_window,
    calc_wait_time,
)
from app.services import whatsapp_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/patient", tags=["Patient"])


# ─────────────────────────────────────────────────────────────────
# POST /patient/book
# ─────────────────────────────────────────────────────────────────

@router.post(
    "/book",
    response_model=BookTokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Book a queue token",
    description=(
        "Issues a new daily token for the patient, calculates the estimated "
        "arrival window, and sends a WhatsApp confirmation message."
    ),
)
async def book_token(
    body: BookTokenRequest,
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    date_key = today_key()

    # ── Validate doctor exists and is active ─────────────────────
    doctor = await db["doctors"].find_one(
        {"doctor_id": body.doctor_id, "is_active": True}
    )
    if not doctor:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Doctor '{body.doctor_id}' not found or not active today.",
        )

    # ── Check for duplicate booking ──────────────────────────────
    existing = await db["daily_tokens"].find_one(
        {
            "doctor_id": body.doctor_id,
            "whatsapp_number": body.whatsapp_number,
            "date_key": date_key,
            "status": {"$nin": [TokenStatus.CANCELLED]},
        }
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Patient already has Token #{existing['token_number']} "
                f"booked with doctor '{body.doctor_id}' today."
            ),
        )

    # ── Fetch clinic for start_time ──────────────────────────────
    clinic = await db["clinics"].find_one({"clinic_id": doctor["clinic_id"]})
    clinic_start_time = clinic.get("start_time", "09:00") if clinic else "09:00"
    avg_consult_time = doctor.get("avg_consult_time", 5)

    # ── Atomically issue next token number ───────────────────────
    updated_state = await db["queue_state"].find_one_and_update(
        {"doctor_id": body.doctor_id, "date_key": date_key},
        {"$inc": {"last_token_issued": 1}},
        upsert=True,
        return_document=True,  # AFTER
    )
    token_number: int = updated_state["last_token_issued"]
    token_id = build_token_id(date_key, body.doctor_id, token_number)

    # ── Compute arrival window ───────────────────────────────────
    arrival_start, arrival_end = calc_arrival_window(
        token_number, avg_consult_time, clinic_start_time
    )

    # ── Persist the token ────────────────────────────────────────
    token_doc = {
        "token_id": token_id,
        "token_number": token_number,
        "doctor_id": body.doctor_id,
        "date_key": date_key,
        "patient_name": body.patient_name,
        "whatsapp_number": body.whatsapp_number,
        "language_pref": body.language_pref,
        "status": TokenStatus.PENDING,
        "alert_sent": False,
        "next_alert_sent": False,
        "created_at": datetime.now(timezone.utc),
    }
    await db["daily_tokens"].insert_one(token_doc)

    logger.info(
        "TOKEN BOOKED | token_id=%s | doctor=%s | patient=%s",
        token_id, body.doctor_id, body.patient_name,
    )

    # ── Send WhatsApp confirmation (non-fatal if fails) ──────────
    try:
        await whatsapp_service.send_token_confirmation(
            to=body.whatsapp_number,
            token_number=token_number,
            doctor_name=doctor.get("name", body.doctor_id),
            arrival_start=arrival_start,
            arrival_end=arrival_end,
            lang=body.language_pref,
        )
    except Exception as exc:
        logger.warning("WhatsApp confirmation failed (token still booked): %s", exc)

    return BookTokenResponse(
        token_id=token_id,
        token_number=token_number,
        doctor_id=body.doctor_id,
        patient_name=body.patient_name,
        estimated_arrival_start=arrival_start,
        estimated_arrival_end=arrival_end,
        message=(
            f"Token #{token_number} booked successfully. "
            f"Estimated arrival: {arrival_start} – {arrival_end}."
        ),
    )


# ─────────────────────────────────────────────────────────────────
# POST /patient/status
# ─────────────────────────────────────────────────────────────────

@router.post(
    "/status",
    response_model=TokenStatusResponse,
    summary="Check live queue status",
    description=(
        "Returns the patient's token number, what's currently being called, "
        "and the estimated wait time in minutes."
    ),
)
async def get_token_status(
    body: TokenStatusRequest,
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    date_key = today_key()

    # ── Find active token ────────────────────────────────────────
    token_doc = await db["daily_tokens"].find_one(
        {
            "whatsapp_number": body.whatsapp_number,
            "doctor_id": body.doctor_id,
            "date_key": date_key,
            "status": {"$nin": [TokenStatus.CANCELLED]},
        }
    )
    if not token_doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active token found for this number today.",
        )

    # ── Fetch live queue position ────────────────────────────────
    state = await db["queue_state"].find_one(
        {"doctor_id": body.doctor_id, "date_key": date_key}
    )
    current_calling = state["current_calling_token"] if state else 0

    # ── Fetch doctor for avg_consult_time ────────────────────────
    doctor = await db["doctors"].find_one({"doctor_id": body.doctor_id})
    avg_consult_time = doctor.get("avg_consult_time", 5) if doctor else 5

    your_token = token_doc["token_number"]
    remaining, wait_minutes = calc_wait_time(your_token, current_calling, avg_consult_time)
    lang = token_doc.get("language_pref", "en")

    # ── Build human-readable message ─────────────────────────────
    if lang == "ta":
        msg = (
            f"தற்போது அழைக்கப்படும் Token: #{current_calling} | "
            f"உங்கள் Token: #{your_token} | "
            f"தோராயமான காத்திருப்பு: {wait_minutes} நிமிடங்கள்"
        )
    else:
        msg = (
            f"Current Token Called: #{current_calling} | "
            f"Your Token: #{your_token} | "
            f"Approx Wait: {wait_minutes} mins."
        )

    return TokenStatusResponse(
        token_number=your_token,
        current_calling_token=current_calling,
        remaining_patients=remaining,
        estimated_wait_minutes=wait_minutes,
        status=token_doc["status"],
        message=msg,
    )


# ─────────────────────────────────────────────────────────────────
# POST /patient/cancel
# ─────────────────────────────────────────────────────────────────

@router.post(
    "/cancel",
    response_model=CancelTokenResponse,
    summary="Cancel a token",
    description=(
        "Marks the patient's token as CANCELLED. "
        "Per spec: does NOT shift or renumber others — it becomes a gap."
    ),
)
async def cancel_token(
    body: CancelTokenRequest,
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    date_key = today_key()

    # ── Find active token ────────────────────────────────────────
    token_doc = await db["daily_tokens"].find_one(
        {
            "whatsapp_number": body.whatsapp_number,
            "doctor_id": body.doctor_id,
            "date_key": date_key,
            "status": {"$nin": [TokenStatus.CANCELLED]},
        }
    )
    if not token_doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active token found for this number today.",
        )

    if token_doc["status"] == TokenStatus.CALLED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Your token is currently being called — cancellation not allowed.",
        )

    # ── Mark as CANCELLED (no renumbering of others) ─────────────
    await db["daily_tokens"].update_one(
        {"token_id": token_doc["token_id"]},
        {"$set": {"status": TokenStatus.CANCELLED}},
    )

    logger.info(
        "TOKEN CANCELLED | token_id=%s | doctor=%s | patient_number=%s",
        token_doc["token_id"], body.doctor_id, body.whatsapp_number,
    )

    # ── Send WhatsApp cancellation confirmation (non-fatal) ──────
    lang = token_doc.get("language_pref", "en")
    try:
        await whatsapp_service.send_cancellation_confirmation(
            to=body.whatsapp_number,
            token_number=token_doc["token_number"],
            lang=lang,
        )
    except Exception as exc:
        logger.warning("WhatsApp cancellation notification failed: %s", exc)

    return CancelTokenResponse(
        token_id=token_doc["token_id"],
        token_number=token_doc["token_number"],
        message=(
            f"Token #{token_doc['token_number']} cancelled successfully. "
            "Other tokens are unaffected."
        ),
    )
