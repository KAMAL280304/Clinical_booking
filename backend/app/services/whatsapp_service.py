"""
app/services/whatsapp_service.py
─────────────────────────────────
WhatsApp Cloud API integration layer.

Responsibilities
────────────────
• Send text messages
• Send Quick Reply button messages  (max 3 buttons — WhatsApp limit)
• Send List Messages                (for >3 doctors)
• High-level helpers for each step in the patient flow

All functions are async (httpx.AsyncClient).
Credentials are read from `settings` (never hard-coded).

WhatsApp API reference
───────────────────────
POST https://graph.facebook.com/v19.0/{phone_number_id}/messages
"""

import logging
import httpx
from app.core.config import settings

logger = logging.getLogger(__name__)

_WA_API_URL = (
    f"https://graph.facebook.com/v19.0"
    f"/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
)
_HEADERS = {
    "Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}",
    "Content-Type": "application/json",
}


# ─────────────────────────────────────────────────────────────────
# Low-level send helpers
# ─────────────────────────────────────────────────────────────────

async def _post(payload: dict) -> dict:
    """Send a WhatsApp API request and return the JSON response."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(_WA_API_URL, headers=_HEADERS, json=payload)
        resp.raise_for_status()
        return resp.json()


async def send_text_message(to: str, text: str) -> dict:
    """Send a plain text WhatsApp message."""
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": text},
    }
    logger.debug("Sending text to %s", to)
    return await _post(payload)


async def send_quick_reply_buttons(to: str, body_text: str, buttons: list[dict]) -> dict:
    """
    Send an interactive message with Quick Reply buttons.

    `buttons` is a list of dicts:
        [{"id": "button_id", "title": "Button Label"}, ...]

    Max 3 buttons (WhatsApp hard limit).
    Button ID max 256 chars, title max 20 chars.
    """
    if len(buttons) > 3:
        raise ValueError("WhatsApp Quick Reply supports max 3 buttons.")

    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "interactive",
        "interactive": {
            "type": "button",
            "body": {"text": body_text},
            "action": {
                "buttons": [
                    {
                        "type": "reply",
                        "reply": {"id": btn["id"], "title": btn["title"]},
                    }
                    for btn in buttons
                ]
            },
        },
    }
    logger.debug("Sending quick-reply buttons to %s", to)
    return await _post(payload)


async def send_list_message(
    to: str,
    header: str,
    body: str,
    button_text: str,
    sections: list[dict],
) -> dict:
    """
    Send a WhatsApp List Message (for >3 doctors).

    `sections` format:
        [
            {
                "title": "Section Title",
                "rows": [
                    {"id": "row_id", "title": "Row Title", "description": "..."},
                    ...
                ]
            }
        ]
    """
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "interactive",
        "interactive": {
            "type": "list",
            "header": {"type": "text", "text": header},
            "body": {"text": body},
            "action": {"button": button_text, "sections": sections},
        },
    }
    logger.debug("Sending list message to %s", to)
    return await _post(payload)


# ─────────────────────────────────────────────────────────────────
# Step 1 — Language Selection
# ─────────────────────────────────────────────────────────────────

async def send_language_selection(to: str) -> dict:
    """Send the language selection greeting (Step 1 of patient flow)."""
    return await send_quick_reply_buttons(
        to=to,
        body_text=(
            "🏥 Welcome to Quick Queue!\n"
            "Please select your preferred language.\n\n"
            "தமிழில் தொடர விரும்புகிறீர்களா?"
        ),
        buttons=[
            {"id": "lang_en", "title": "English"},
            {"id": "lang_ta", "title": "தமிழ்"},
        ],
    )


# ─────────────────────────────────────────────────────────────────
# Step 2 — DPDP Consent
# ─────────────────────────────────────────────────────────────────

_CONSENT_TEXT = {
    "en": (
        "📋 *Data Privacy Notice* (DPDP Act, 2023)\n\n"
        "We will store your *name* and *WhatsApp number* only to manage your "
        "queue token. This data is automatically deleted after 24 hours.\n\n"
        "Do you consent to proceed?"
    ),
    "ta": (
        "📋 *தரவு தனியுரிமை அறிவிப்பு* (DPDP சட்டம், 2023)\n\n"
        "உங்கள் *பெயர்* மற்றும் *WhatsApp எண்* மட்டுமே சேமிக்கப்படும். "
        "இந்தத் தரவு 24 மணி நேரத்திற்குப் பிறகு தானாகவே நீக்கப்படும்.\n\n"
        "தொடர ஒப்புக்கொள்கிறீர்களா?"
    ),
}

_CONSENT_BUTTONS = {
    "en": [
        {"id": "consent_accept", "title": "✅ I Agree"},
        {"id": "consent_decline", "title": "❌ Decline"},
    ],
    "ta": [
        {"id": "consent_accept", "title": "✅ ஒப்புக்கொள்கிறேன்"},
        {"id": "consent_decline", "title": "❌ மறுக்கிறேன்"},
    ],
}


async def send_consent_message(to: str, lang: str = "en") -> dict:
    """Send the DPDP-compliant consent message (Step 2)."""
    return await send_quick_reply_buttons(
        to=to,
        body_text=_CONSENT_TEXT.get(lang, _CONSENT_TEXT["en"]),
        buttons=_CONSENT_BUTTONS.get(lang, _CONSENT_BUTTONS["en"]),
    )


# ─────────────────────────────────────────────────────────────────
# Step 3 — Doctor Selection
# ─────────────────────────────────────────────────────────────────

_DOCTOR_SELECT_BODY = {
    "en": "🩺 Please select a doctor:",
    "ta": "🩺 மருத்துவரை தேர்வு செய்யவும்:",
}

_DOCTOR_SELECT_BUTTON = {
    "en": "View Doctors",
    "ta": "மருத்துவர்களை காண்க",
}


async def send_doctor_selection(to: str, doctors: list[dict], lang: str = "en") -> dict:
    """
    Send doctor selection — Quick Reply (≤3) or List Message (>3).

    Each doctor dict must have: doctor_id, name, specialization
    """
    body_text = _DOCTOR_SELECT_BODY.get(lang, _DOCTOR_SELECT_BODY["en"])

    if len(doctors) <= 3:
        buttons = [
            {
                "id": f"doc_{doc['doctor_id']}",
                # Title max 20 chars — truncate if needed
                "title": doc["name"][:20],
            }
            for doc in doctors
        ]
        return await send_quick_reply_buttons(to=to, body_text=body_text, buttons=buttons)

    # >3 doctors — use List Message
    rows = [
        {
            "id": f"doc_{doc['doctor_id']}",
            "title": doc["name"][:24],
            "description": doc.get("specialization", "")[:72],
        }
        for doc in doctors
    ]
    return await send_list_message(
        to=to,
        header="Quick Queue",
        body=body_text,
        button_text=_DOCTOR_SELECT_BUTTON.get(lang, _DOCTOR_SELECT_BUTTON["en"]),
        sections=[{"title": "Available Doctors", "rows": rows}],
    )


# ─────────────────────────────────────────────────────────────────
# Step 4 — Name Collection prompt
# ─────────────────────────────────────────────────────────────────

_NAME_PROMPT = {
    "en": "👤 Please reply with your *first name* to book the token.",
    "ta": "👤 உங்கள் *பெயரை* பதில் அனுப்பவும் (token பதிவு செய்ய)।",
}


async def send_name_prompt(to: str, lang: str = "en") -> dict:
    """Ask patient for their name (the only free-text input in the flow)."""
    return await send_text_message(to, _NAME_PROMPT.get(lang, _NAME_PROMPT["en"]))


# ─────────────────────────────────────────────────────────────────
# Step 5 — Token Confirmation
# ─────────────────────────────────────────────────────────────────

async def send_token_confirmation(
    to: str,
    token_number: int,
    doctor_name: str,
    arrival_start: str,
    arrival_end: str,
    lang: str = "en",
) -> dict:
    """Send token booking confirmation with estimated arrival window."""
    if lang == "ta":
        text = (
            f"✅ *உங்கள் Token பதிவு செய்யப்பட்டது!*\n\n"
            f"🎫 Token எண்: *#{token_number}*\n"
            f"👨‍⚕️ மருத்துவர்: {doctor_name}\n"
            f"🕐 மதிப்பிடப்பட்ட வருகை நேரம்: *{arrival_start} – {arrival_end}*"
        )
        buttons = [
            {"id": "cmd_status", "title": "நிலை அறிதல்"},
            {"id": "cmd_cancel", "title": "ரத்து செய்"},
        ]
    else:
        text = (
            f"✅ *Your token is confirmed!*\n\n"
            f"🎫 Token Number: *#{token_number}*\n"
            f"👨‍⚕️ Doctor: {doctor_name}\n"
            f"🕐 Estimated Arrival Window: *{arrival_start} – {arrival_end}*"
        )
        buttons = [
            {"id": "cmd_status", "title": "Check Status"},
            {"id": "cmd_cancel", "title": "Cancel Token"},
        ]
    return await send_quick_reply_buttons(to=to, body_text=text, buttons=buttons)

# ─────────────────────────────────────────────────────────────────
# Booked Menu (Interactive command menu)
# ─────────────────────────────────────────────────────────────────

async def send_booked_menu(to: str, lang: str = "en") -> dict:
    """Interactive menu for patients who already hold an active token."""
    if lang == "ta":
        text = "இன்று உங்களுக்கு ஏற்கனவே active token உள்ளது. நீங்கள் என்ன செய்ய விரும்புகிறீர்கள்?"
        buttons = [
            {"id": "cmd_status", "title": "நிலை அறிதல்"},
            {"id": "cmd_cancel", "title": "ரத்து செய்"},
        ]
    else:
        text = "You already have an active token for today. What would you like to do?"
        buttons = [
            {"id": "cmd_status", "title": "Check Status"},
            {"id": "cmd_cancel", "title": "Cancel Token"},
        ]
    return await send_quick_reply_buttons(to=to, body_text=text, buttons=buttons)


# ─────────────────────────────────────────────────────────────────
# Status / Alert messages
# ─────────────────────────────────────────────────────────────────

async def send_status_message(
    to: str,
    current_token: int,
    your_token: int,
    wait_minutes: int,
    lang: str = "en",
) -> dict:
    """Reply to a patient 'Status' command."""
    if lang == "ta":
        text = (
            f"📊 *தற்போதைய நிலை*\n\n"
            f"🔔 இப்போது அழைக்கப்படும் Token: *#{current_token}*\n"
            f"🎫 உங்கள் Token: *#{your_token}*\n"
            f"⏳ தோராயமான காத்திருப்பு: *{wait_minutes} நிமிடங்கள்*"
        )
    else:
        text = (
            f"📊 *Queue Status*\n\n"
            f"🔔 Current Token Called: *#{current_token}*\n"
            f"🎫 Your Token: *#{your_token}*\n"
            f"⏳ Approx Wait: *{wait_minutes} mins*"
        )
    return await send_text_message(to, text)


async def send_five_patient_alert(to: str, lang: str = "en") -> dict:
    """'5 patients ahead' alert — triggers when current_token + 5 == patient_token."""
    if lang == "ta":
        text = (
            "🚶 *Vanakkam!* உங்களுக்கு முன்பு 5 நபர்கள் மட்டுமே உள்ளனர்.\n"
            "இப்போது கிளம்பி கிளினிக்கிற்கு வருமாறு கேட்டுக்கொள்கிறோம். 🏥"
        )
    else:
        text = (
            "🚶 *Vanakkam!* 5 patients are ahead of you.\n"
            "Please start heading to the clinic now. 🏥"
        )
    return await send_text_message(to, text)


async def send_next_in_line_alert(to: str, lang: str = "en") -> dict:
    """'You are next' alert — triggers when current_token + 1 == patient_token."""
    if lang == "ta":
        text = "🔔 *உங்கள் முறை அடுத்தது!* தயாராக இருக்கவும். 🩺"
    else:
        text = "🔔 *Your turn is next!* Please be ready. 🩺"
    return await send_text_message(to, text)


async def send_cancellation_confirmation(to: str, token_number: int, lang: str = "en") -> dict:
    """Confirm token cancellation to patient."""
    if lang == "ta":
        text = f"✅ உங்கள் Token *#{token_number}* ரத்து செய்யப்பட்டது."
    else:
        text = f"✅ Your Token *#{token_number}* has been cancelled."
    return await send_text_message(to, text)


async def send_error_message(to: str, lang: str = "en") -> dict:
    """Generic error / unrecognised input reply."""
    if lang == "ta":
        text = (
            "⚠️ மன்னிக்கவும், உங்கள் செய்தி புரியவில்லை.\n"
            "நிலை அறிய *Status* அல்லது ரத்து செய்ய *Cancel* என்று தட்டச்சு செய்யவும்."
        )
    else:
        text = (
            "⚠️ Sorry, I didn't understand that.\n"
            "Type *Status* to check your queue or *Cancel* to cancel your token."
        )
    return await send_text_message(to, text)

async def send_decline_message(to: str, lang: str = "en") -> dict:
    """Sent when patient declines consent."""
    if lang == "ta":
        text = "நன்றி. உங்கள் தரவு எதுவும் சேமிக்கப்படவில்லை. மீண்டும் வரவேற்கிறோம்."
    else:
        text = "Thank you. No data has been stored. You can start again anytime by messaging us."
    return await send_text_message(to, text)
