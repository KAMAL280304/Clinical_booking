"""
app/routes/queue.py
────────────────────
Nurse Dashboard API — NEXT, SKIP, RECALL endpoints.

All endpoints are POST (state-mutating).
Alert logic is triggered *after* the queue state update
by importing alert_service (wired in Step 6).
"""

import logging
from fastapi import APIRouter, Depends, HTTPException, status
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.db.mongodb import get_db
from app.schemas.token_schema import (
    NextRequest,
    SkipRequest,
    RecallRequest,
    QueueActionResponse,
)
from app.services import queue_service

# alert_service is imported lazily here; fully implemented in Step 6.
# Import at module level so it's ready when alerts are wired.
from app.services import alert_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/queue", tags=["Nurse Dashboard"])


# ──────────────────────────────────────────────────────────────────
# POST /queue/next
# ──────────────────────────────────────────────────────────────────

@router.post(
    "/next",
    response_model=QueueActionResponse,
    summary="Call the next token",
    description=(
        "Increments the current calling token, automatically skipping any "
        "cancelled tokens.  Fires the 5-patient and next-turn WhatsApp alerts."
    ),
)
async def next_token(
    body: NextRequest,
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    try:
        result = await queue_service.process_next(db, body.doctor_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    # Fire alerts asynchronously (non-blocking) — Step 6 implements these
    try:
        await alert_service.trigger_alerts(db, body.doctor_id, result["current_calling_token"])
    except Exception as exc:  # pragma: no cover — alert failures must not break NEXT
        logger.warning("Alert trigger failed (non-fatal): %s", exc)

    return QueueActionResponse(
        doctor_id=body.doctor_id,
        current_calling_token=result["current_calling_token"],
        action="next",
        message=(
            f"Now calling Token #{result['current_calling_token']}."
            + (" (Cancelled tokens were auto-skipped.)" if result["skipped_cancelled"] else "")
        ),
    )


# ──────────────────────────────────────────────────────────────────
# POST /queue/skip
# ──────────────────────────────────────────────────────────────────

@router.post(
    "/skip",
    response_model=QueueActionResponse,
    summary="Skip the current token",
    description=(
        "Marks the currently called token as SKIPPED and immediately advances "
        "to the next pending token.  Skipped patients can be recalled later."
    ),
)
async def skip_token(
    body: SkipRequest,
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    try:
        result = await queue_service.process_skip(db, body.doctor_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    # Fire alerts for the new current token
    try:
        await alert_service.trigger_alerts(db, body.doctor_id, result["current_calling_token"])
    except Exception as exc:
        logger.warning("Alert trigger failed (non-fatal): %s", exc)

    return QueueActionResponse(
        doctor_id=body.doctor_id,
        current_calling_token=result["current_calling_token"],
        action="skip",
        message=result.get("message", f"Token #{result.get('skipped_token')} skipped."),
    )


# ──────────────────────────────────────────────────────────────────
# POST /queue/recall
# ──────────────────────────────────────────────────────────────────

@router.post(
    "/recall",
    response_model=QueueActionResponse,
    summary="Recall a previously skipped token",
    description=(
        "Marks a specific skipped or missed token as CALLED again. "
        "Does NOT change the current_calling_token counter — the nurse "
        "handles this patient out-of-sequence."
    ),
)
async def recall_token(
    body: RecallRequest,
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    try:
        result = await queue_service.process_recall(db, body.doctor_id, body.token_number)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    return QueueActionResponse(
        doctor_id=body.doctor_id,
        current_calling_token=result["current_calling_token"],
        action="recall",
        message=result["message"],
    )


# ──────────────────────────────────────────────────────────────────
# GET /queue/list/{doctor_id}
# ──────────────────────────────────────────────────────────────────

@router.get(
    "/list/{doctor_id}",
    summary="Get full queue list for today",
    description="Returns all tokens for the doctor today, ordered by token number.",
)
async def get_queue_list(
    doctor_id: str,
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    tokens = await queue_service.get_queue_list(db, doctor_id)
    state = await queue_service._get_queue_state(db, doctor_id)
    return {
        "doctor_id": doctor_id,
        "current_calling_token": state.get("current_calling_token", 0) if state else 0,
        "last_token_issued": state.get("last_token_issued", 0) if state else 0,
        "tokens": tokens,
    }

# ──────────────────────────────────────────────────────────────────
# GET /queue/doctors
# ──────────────────────────────────────────────────────────────────

@router.get(
    "/doctors",
    summary="Get active doctors",
    description="Returns a list of all active doctors for the frontend dropdown.",
)
async def get_doctors(
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    doctors = await db["doctors"].find({"is_active": True}, {"_id": 0}).to_list(length=100)
    return doctors
