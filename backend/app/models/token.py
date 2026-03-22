"""
app/models/token.py
───────────────────
MongoDB document model for the `daily_tokens` collection.

DPDP Act compliance:
  • TTL index (86 400 s) applied in mongodb.py — auto-purge after 24 h
  • Minimal personal data: only name + WhatsApp number stored

Token ID format: YYYYMMDD_DR001_T025
"""

from datetime import datetime, timezone
from enum import Enum
from pydantic import BaseModel, Field


# ─────────────────────────────────────────────────────────────────
# Enums
# ─────────────────────────────────────────────────────────────────

class TokenStatus(str, Enum):
    PENDING   = "pending"
    CALLED    = "called"
    CANCELLED = "cancelled"
    SKIPPED   = "skipped"


class LanguagePref(str, Enum):
    ENGLISH = "en"
    TAMIL   = "ta"


# ─────────────────────────────────────────────────────────────────
# Main model
# ─────────────────────────────────────────────────────────────────

class DailyToken(BaseModel):
    """
    Primary transaction record.

    Fields
    ──────
    token_id          : Composite PK   → YYYYMMDD_<doctor_id>_T<token_number:03d>
    token_number      : Integer sequence starting at 1 each day per doctor
    doctor_id         : FK → doctors.doctor_id
    date_key          : "YYYYMMDD" string — used for per-day scoping queries
    patient_name      : First name only (minimal data — DPDP)
    whatsapp_number   : Full number with country code  (e.g. "919876543210")
    language_pref     : "en" | "ta"  — saved for future messages
    status            : pending | called | cancelled | skipped
    alert_sent        : True when the "5 patients ahead" WhatsApp alert fired
    next_alert_sent   : True when the "you are next" WhatsApp alert fired
    created_at        : UTC timestamp — TTL index uses this field
    """

    token_id: str = Field(..., description="Composite PK: YYYYMMDD_DR001_T025")
    token_number: int = Field(..., ge=1, description="Sequential token number (1-based)")
    doctor_id: str
    date_key: str = Field(..., description="YYYYMMDD string for daily scoping")
    patient_name: str = Field(..., min_length=1, max_length=100)
    whatsapp_number: str = Field(
        ...,
        description="WhatsApp number with country code, no + prefix (e.g. 919876543210)",
        pattern=r"^\d{10,15}$",
    )
    language_pref: LanguagePref = LanguagePref.ENGLISH
    status: TokenStatus = TokenStatus.PENDING
    alert_sent: bool = Field(
        default=False,
        description="True once the '5 patients ahead' alert has been sent",
    )
    next_alert_sent: bool = Field(
        default=False,
        description="True once the 'you are next' alert has been sent",
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC creation timestamp — TTL index uses this field",
    )

    class Config:
        populate_by_name = True
        use_enum_values = True
