"""
app/models/clinic.py
────────────────────
MongoDB document model for the `clinics` collection.
Uses Pydantic v2 with Motor-compatible field aliasing.
"""

from pydantic import BaseModel, Field
from typing import Optional


class Clinic(BaseModel):
    """
    Represents a clinic stored in the `clinics` collection.

    Fields
    ──────
    clinic_id          : Unique identifier  (e.g. "CLN001")
    name               : Display name of the clinic
    location           : Address / locality in Chennai
    start_time         : Clinic opens at HH:MM (24-hour, IST)
                         Used as base for arrival window calculations.
    avg_consult_time   : Default minutes per patient for this clinic.
                         Overridden per-doctor during onboarding.
    """

    clinic_id: str = Field(..., description="Unique clinic identifier")
    name: str = Field(..., description="Clinic display name")
    location: str = Field(..., description="Clinic address / locality")
    start_time: str = Field(
        ...,
        description="Clinic opening time in HH:MM 24-hour format (IST)",
        pattern=r"^\d{2}:\d{2}$",
    )
    avg_consult_time: int = Field(
        default=5,
        ge=1,
        le=60,
        description="Default consultation minutes per patient (can be overridden per doctor)",
    )

    class Config:
        # Allow population via MongoDB _id field if needed
        populate_by_name = True


class ClinicCreate(BaseModel):
    """Request body for creating a new clinic."""

    clinic_id: str
    name: str
    location: str
    start_time: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    avg_consult_time: int = Field(default=5, ge=1, le=60)


class ClinicOut(Clinic):
    """Response model — same as Clinic but excludes internal fields in future."""
    pass
