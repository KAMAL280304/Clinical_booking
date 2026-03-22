"""
app/models/queue_state.py
─────────────────────────
MongoDB document model for the `queue_state` collection.

One document per doctor.
This is the single source of truth for:
  • Which token is currently being called
  • The highest token issued today

The `current_calling_token` field is incremented atomically
(find_one_and_update with $inc) to ensure concurrency safety.
"""

from pydantic import BaseModel, Field


class QueueState(BaseModel):
    """
    Tracks the live queue position for a single doctor.

    Fields
    ──────
    doctor_id              : FK → doctors.doctor_id  (unique index)
    date_key               : "YYYYMMDD" — reset each day
    current_calling_token  : The token number currently being served
                             Starts at 0 (no one called yet).
    last_token_issued      : Highest token number given out today.
                             Incremented atomically on each booking.
    """

    doctor_id: str = Field(..., description="Owning doctor ID")
    date_key: str = Field(..., description="YYYYMMDD — resets daily")
    current_calling_token: int = Field(
        default=0,
        ge=0,
        description="Token number currently being served (0 = none yet)",
    )
    last_token_issued: int = Field(
        default=0,
        ge=0,
        description="Latest token number issued; next token = this + 1",
    )

    class Config:
        populate_by_name = True


class QueueStateOut(QueueState):
    """Response model — same as QueueState."""
    pass
