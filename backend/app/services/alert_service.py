import logging
from motor.motor_asyncio import AsyncIOMotorDatabase
from app.services import whatsapp_service
from app.services.queue_service import _today_key

logger = logging.getLogger(__name__)

async def trigger_alerts(db: AsyncIOMotorDatabase, doctor_id: str, current_token: int) -> None:
    """
    Called every time the Nurse clicks NEXT or SKIP.
    Checks the queue and fires two WhatsApp alerts:
      1. '5 patients ahead' (for current_token + 5)
      2. 'You are next'     (for current_token + 1)
    """
    date_key = _today_key()

    # 1. 5-patients ahead alert
    five_away = current_token + 5
    token_5 = await db["daily_tokens"].find_one({
        "doctor_id": doctor_id,
        "date_key": date_key,
        "token_number": five_away,
        "status": "pending",
        "alert_sent": False
    })
    
    if token_5:
        logger.info(">> ALERT TRIGGER: Sending '5 patients ahead' to Token #%s", five_away)
        try:
            await whatsapp_service.send_five_patient_alert(
                to=token_5["whatsapp_number"],
                lang=token_5["language_pref"]
            )
            await db["daily_tokens"].update_one(
                {"_id": token_5["_id"]},
                {"$set": {"alert_sent": True}}
            )
        except Exception as e:
            logger.warning(">> ALERT FAILED for Token #%s: %s", five_away, e)

    # 2. Next-in-line alert
    one_away = current_token + 1
    token_1 = await db["daily_tokens"].find_one({
        "doctor_id": doctor_id,
        "date_key": date_key,
        "token_number": one_away,
        "status": "pending",
        "next_alert_sent": False
    })
    
    if token_1:
        logger.info(">> ALERT TRIGGER: Sending 'You are next' to Token #%s", one_away)
        try:
            await whatsapp_service.send_next_in_line_alert(
                to=token_1["whatsapp_number"],
                lang=token_1["language_pref"]
            )
            await db["daily_tokens"].update_one(
                {"_id": token_1["_id"]},
                {"$set": {"next_alert_sent": True}}
            )
        except Exception as e:
            logger.warning(">> ALERT FAILED for Token #%s: %s", one_away, e)
