"""
app/models/doctor.py
────────────────────
MongoDB document model for the `doctors` collection.
Each doctor belongs to one clinic and carries their own
avg_consult_time (overrides the clinic default).
"""

from pydantic import BaseModel, Field
from typing import Optional


class Doctor(BaseModel):
    """
    Represents a doctor stored in the `doctors` collection.

    Fields
    ──────
    doctor_id          : Unique identifier (e.g. "DR001")
    name               : Full name with title  (e.g. "Dr. Priya Rajan")
    clinic_id          : Foreign key → clinics.clinic_id
    specialization     : Medical specialization (e.g. "General Physician")
    avg_consult_time   : Per-doctor consultation time in minutes.
                         Set during onboarding based on discussion with doctor.
                         Overrides the clinic's default avg_consult_time.
    is_active          : Soft-delete / availability flag.
    """

    doctor_id: str = Field(..., description="Unique doctor identifier  (e.g. DR001)")
    name: str = Field(..., description="Doctor's full name with title")
    clinic_id: str = Field(..., description="Owning clinic ID")
    specialization: str = Field(
        default="General Physician",
        description="Medical specialization",
    )
    avg_consult_time: int = Field(
        default=5,
        ge=1,
        le=60,
        description="Minutes per patient (overrides clinic default)",
    )
    is_active: bool = Field(default=True, description="Whether the doctor is accepting tokens today")

    class Config:
        populate_by_name = True


class DoctorCreate(BaseModel):
    """Request body for registering a new doctor."""

    doctor_id: str
    name: str
    clinic_id: str
    specialization: str = "General Physician"
    avg_consult_time: int = Field(default=5, ge=1, le=60)


class DoctorOut(Doctor):
    """Response model returned to API consumers."""
    pass
