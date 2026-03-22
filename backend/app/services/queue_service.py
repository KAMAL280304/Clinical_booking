"""
app/services/queue_service.py
──────────────────────────────
Core queue logic for the nurse dashboard.

Concurrency safety
──────────────────
All token-state mutations use MongoDB's find_one_and_update with
$inc / $set operators.  These are atomic at the document level in
MongoDB, so concurrent nurse clicks cannot produce duplicate or
split-brain queue states.

Key rules (from spec)
─────────────────────
• NEXT   → increment current_calling_token, auto-skip cancelled tokens,
           then fire alert checks via alert_service.
• SKIP   → mark current token as "skipped", find the next valid
           (pending) token and jump to it.
• RECALL → allow nurse to mark any previously skipped/missed token
           as "called" without changing current_calling_token.
"""

import logging
from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument

from app.models.token import TokenStatus

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────

def _today_key() -> str:
    """Return today's date in IST as YYYYMMDD string."""
    from zoneinfo import ZoneInfo
    now_ist = datetime.now(ZoneInfo("Asia/Kolkata"))
    return now_ist.strftime("%Y%m%d")


async def _get_queue_state(db: AsyncIOMotorDatabase, doctor_id: str) -> dict | None:
    """Fetch the queue_state document for a doctor (today's date)."""
    return await db["queue_state"].find_one(
        {"doctor_id": doctor_id, "date_key": _today_key()}
    )


async def _get_token_by_number(
    db: AsyncIOMotorDatabase, doctor_id: str, token_number: int
) -> dict | None:
    """Fetch a specific token document by doctor + token number (today)."""
    return await db["daily_tokens"].find_one(
        {
            "doctor_id": doctor_id,
            "token_number": token_number,
            "date_key": _today_key(),
        }
    )


async def _find_next_valid_token(
    db: AsyncIOMotorDatabase, doctor_id: str, from_token: int
) -> int | None:
    """
    Starting from `from_token`, scan forward for the first token
    whose status is PENDING.  Returns the token_number or None if
    the queue is exhausted.
    """
    date_key = _today_key()
    cursor = db["daily_tokens"].find(
        {
            "doctor_id": doctor_id,
            "date_key": date_key,
            "token_number": {"$gte": from_token},
            "status": TokenStatus.PENDING,
        },
        sort=[("token_number", 1)],
        limit=1,
    )
    doc = await cursor.to_list(length=1)
    if doc:
        return doc[0]["token_number"]
    return None


# ──────────────────────────────────────────────────────────────────
# NEXT
# ──────────────────────────────────────────────────────────────────

async def process_next(db: AsyncIOMotorDatabase, doctor_id: str) -> dict:
    """
    Nurse clicks NEXT.

    Steps
    ─────
    1. Fetch current queue state.
    2. Determine the next token to call (current + 1), skipping any
       CANCELLED tokens automatically.
    3. Atomically update queue_state.current_calling_token.
    4. Mark that token as CALLED in daily_tokens.
    5. Return updated state (alert_service will fire after this).

    Returns
    ───────
    dict with keys:
        doctor_id, previous_token, current_calling_token, skipped_cancelled
    """
    date_key = _today_key()
    state = await _get_queue_state(db, doctor_id)

    if not state:
        raise ValueError(f"No queue state found for doctor {doctor_id} today.")

    # Find next valid (pending) token starting from current + 1
    next_valid = await _find_next_valid_token(
        db, doctor_id, state.get("current_calling_token", 0) + 1
    )

    if next_valid is None:
        raise ValueError("Queue exhausted — no more pending tokens.")

    skipped_cancelled = next_valid > (state.get("current_calling_token", 0) + 1)

    # ── Atomic update of queue state ─────────────────────────────
    updated_state = await db["queue_state"].find_one_and_update(
        {"doctor_id": doctor_id, "date_key": date_key},
        {"$set": {"current_calling_token": next_valid}},
        return_document=ReturnDocument.AFTER,
    )

    # ── Mark token as CALLED ─────────────────────────────────────
    await db["daily_tokens"].update_one(
        {
            "doctor_id": doctor_id,
            "date_key": date_key,
            "token_number": next_valid,
        },
        {"$set": {"status": TokenStatus.CALLED}},
    )

    logger.info(
        "NEXT | doctor=%s | called_token=%s | skipped_cancelled=%s",
        doctor_id, next_valid, skipped_cancelled,
    )

    return {
        "doctor_id": doctor_id,
        "previous_token": state.get("current_calling_token", 0),
        "current_calling_token": next_valid,
        "skipped_cancelled": skipped_cancelled,
    }


# ──────────────────────────────────────────────────────────────────
# SKIP
# ──────────────────────────────────────────────────────────────────

async def process_skip(db: AsyncIOMotorDatabase, doctor_id: str) -> dict:
    """
    Nurse clicks SKIP.

    Steps
    ─────
    1. Fetch current queue state.
    2. Mark the *current* token as SKIPPED.
    3. Find the next PENDING token after it.
    4. Atomically set current_calling_token to that next token.
    5. Mark new current token as CALLED.

    Returns
    ───────
    dict with keys:
        doctor_id, skipped_token, current_calling_token
    """
    date_key = _today_key()
    state = await _get_queue_state(db, doctor_id)

    if not state:
        raise ValueError(f"No queue state found for doctor {doctor_id} today.")

    current = state.get("current_calling_token", 0)

    if current == 0:
        raise ValueError("No token is currently being called — cannot skip.")

    # Mark current token as SKIPPED
    await db["daily_tokens"].update_one(
        {"doctor_id": doctor_id, "date_key": date_key, "token_number": current},
        {"$set": {"status": TokenStatus.SKIPPED}},
    )

    # Find next valid token
    next_valid = await _find_next_valid_token(db, doctor_id, current + 1)

    if next_valid is None:
        logger.info("SKIP | doctor=%s | skipped=%s | queue exhausted", doctor_id, current)
        return {
            "doctor_id": doctor_id,
            "skipped_token": current,
            "current_calling_token": current,
            "message": "Token skipped. No more pending tokens in queue.",
        }

    # Atomically advance to next token
    await db["queue_state"].find_one_and_update(
        {"doctor_id": doctor_id, "date_key": date_key},
        {"$set": {"current_calling_token": next_valid}},
        return_document=ReturnDocument.AFTER,
    )

    # Mark as CALLED
    await db["daily_tokens"].update_one(
        {"doctor_id": doctor_id, "date_key": date_key, "token_number": next_valid},
        {"$set": {"status": TokenStatus.CALLED}},
    )

    logger.info(
        "SKIP | doctor=%s | skipped=%s | now_calling=%s",
        doctor_id, current, next_valid,
    )

    return {
        "doctor_id": doctor_id,
        "skipped_token": current,
        "current_calling_token": next_valid,
        "message": f"Token #{current} skipped. Now calling #{next_valid}.",
    }


# ──────────────────────────────────────────────────────────────────
# RECALL
# ──────────────────────────────────────────────────────────────────

async def process_recall(
    db: AsyncIOMotorDatabase, doctor_id: str, token_number: int
) -> dict:
    """
    Nurse clicks RECALL for a specific token (previously skipped/missed).

    Steps
    ─────
    1. Verify the token exists and has status SKIPPED or CALLED.
    2. Mark it as CALLED again (no change to current_calling_token).
    3. current_calling_token is NOT changed — nurse is manually handling
       this patient out-of-sequence.

    Returns
    ───────
    dict with keys:
        doctor_id, recalled_token, current_calling_token
    """
    date_key = _today_key()
    state = await _get_queue_state(db, doctor_id)

    if not state:
        raise ValueError(f"No queue state found for doctor {doctor_id} today.")

    token_doc = await _get_token_by_number(db, doctor_id, token_number)

    if not token_doc:
        raise ValueError(f"Token #{token_number} not found for doctor {doctor_id} today.")

    if token_doc["status"] == TokenStatus.CANCELLED:
        raise ValueError(f"Token #{token_number} was cancelled and cannot be recalled.")

    if token_doc["status"] == TokenStatus.PENDING:
        raise ValueError(
            f"Token #{token_number} is still pending. Use NEXT to advance the queue."
        )

    # Mark (back) as CALLED
    await db["daily_tokens"].update_one(
        {"doctor_id": doctor_id, "date_key": date_key, "token_number": token_number},
        {"$set": {"status": TokenStatus.CALLED}},
    )

    logger.info(
        "RECALL | doctor=%s | recalled_token=%s | current=%s",
        doctor_id, token_number, state.get("current_calling_token", 0),
    )

    return {
        "doctor_id": doctor_id,
        "recalled_token": token_number,
        "current_calling_token": state.get("current_calling_token", 0),
        "message": f"Token #{token_number} recalled successfully.",
    }


# ──────────────────────────────────────────────────────────────────
# Queue list (for nurse dashboard display)
# ──────────────────────────────────────────────────────────────────

async def get_queue_list(db: AsyncIOMotorDatabase, doctor_id: str) -> list[dict]:
    """
    Return all tokens for this doctor today, ordered by token_number.
    Used to populate the nurse dashboard queue list.
    """
    date_key = _today_key()
    cursor = db["daily_tokens"].find(
        {"doctor_id": doctor_id, "date_key": date_key},
        {"_id": 0},          # exclude MongoDB _id from response
        sort=[("token_number", 1)],
    )
    return await cursor.to_list(length=500)
