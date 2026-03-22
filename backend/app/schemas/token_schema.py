"""
app/schemas/token_schema.py
────────────────────────────
Pydantic request / response schemas for the patient-facing APIs.

Kept separate from models so that:
  • Models  = shape of data stored in MongoDB
  • Schemas = shape of data accepted / returned by the HTTP API
"""

from pydantic import BaseModel, Field
from typing import Optional
from app.models.token import TokenStatus, LanguagePref


# ─────────────────────────────────────────────────────────────────
# Booking
# ─────────────────────────────────────────────────────────────────

class BookTokenRequest(BaseModel):
    """
    Request body for POST /patient/book

    whatsapp_number → used as patient identifier (no auth needed).
    """

    doctor_id: str = Field(..., description="Doctor to book with")
    patient_name: str = Field(..., min_length=1, max_length=100)
    whatsapp_number: str = Field(
        ...,
        pattern=r"^\d{10,15}$",
        description="WhatsApp number with country code, no + (e.g. 919876543210)",
    )
    language_pref: LanguagePref = Field(
        default=LanguagePref.ENGLISH,
        description="Preferred language for WhatsApp messages: 'en' or 'ta'",
    )


class BookTokenResponse(BaseModel):
    """Response body for a successful token booking."""

    token_id: str
    token_number: int
    doctor_id: str
    patient_name: str
    estimated_arrival_start: str = Field(
        ..., description="Estimated earliest arrival time (HH:MM IST)"
    )
    estimated_arrival_end: str = Field(
        ..., description="Estimated latest arrival time — start + 30 min buffer (HH:MM IST)"
    )
    message: str = Field(..., description="Confirmation message in patient's language")


# ─────────────────────────────────────────────────────────────────
# Status
# ─────────────────────────────────────────────────────────────────

class TokenStatusRequest(BaseModel):
    """
    Request body for POST /patient/status

    Patient identifies themselves by WhatsApp number + doctor.
    """

    whatsapp_number: str = Field(..., pattern=r"^\d{10,15}$")
    doctor_id: str


class TokenStatusResponse(BaseModel):
    """Live status response shown when patient types 'Status'."""

    token_number: int
    current_calling_token: int
    remaining_patients: int
    estimated_wait_minutes: int
    status: TokenStatus
    message: str = Field(..., description="Human-readable status in patient's language")


# ─────────────────────────────────────────────────────────────────
# Cancel
# ─────────────────────────────────────────────────────────────────

class CancelTokenRequest(BaseModel):
    """
    Request body for POST /patient/cancel

    Strict rule per spec: cancellation marks token as 'cancelled'
    but does NOT shift or renumber others — it becomes a gap.
    """

    whatsapp_number: str = Field(..., pattern=r"^\d{10,15}$")
    doctor_id: str


class CancelTokenResponse(BaseModel):
    token_id: str
    token_number: int
    message: str


# ─────────────────────────────────────────────────────────────────
# Nurse Queue endpoints
# ─────────────────────────────────────────────────────────────────

class NextRequest(BaseModel):
    """Request body for POST /queue/next"""
    doctor_id: str


class SkipRequest(BaseModel):
    """Request body for POST /queue/skip"""
    doctor_id: str


class RecallRequest(BaseModel):
    """
    Request body for POST /queue/recall
    Nurse specifies which token number to recall.
    """
    doctor_id: str
    token_number: int = Field(..., ge=1)


class QueueActionResponse(BaseModel):
    """Generic response for nurse queue actions (next / skip / recall)."""
    doctor_id: str
    current_calling_token: int
    action: str = Field(..., description="'next' | 'skip' | 'recall'")
    message: str
