"""
app/utils/helpers.py
─────────────────────
Shared utility functions used across the backend.
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def today_key() -> str:
    """Return today's date in IST as a YYYYMMDD string."""
    return datetime.now(IST).strftime("%Y%m%d")


def build_token_id(date_key: str, doctor_id: str, token_number: int) -> str:
    """
    Construct the composite token ID per spec format.

    Example: build_token_id("20260321", "DR001", 25) → "20260321_DR001_T025"
    """
    return f"{date_key}_{doctor_id}_T{token_number:03d}"


def calc_arrival_window(
    token_number: int,
    avg_consult_time: int,
    clinic_start_time: str,
) -> tuple[str, str]:
    """
    Calculate the estimated arrival window for a patient.

    Formula (per spec):
        Arrival_Start = (token_number - 1) × avg_consult_time + clinic_start
        Arrival_End   = Arrival_Start + 30 mins  (cushion buffer)

    Args:
        token_number      : Patient's token number (1-based)
        avg_consult_time  : Minutes per patient for this doctor
        clinic_start_time : "HH:MM" string in 24-hour IST format

    Returns:
        (arrival_start_str, arrival_end_str) formatted as "HH:MM AM/PM"
    """
    h, m = map(int, clinic_start_time.split(":"))
    today = datetime.now(IST).date()
    clinic_start = datetime(today.year, today.month, today.day, h, m, tzinfo=IST)

    arrival_start = clinic_start + timedelta(minutes=(token_number - 1) * avg_consult_time)
    arrival_end = arrival_start + timedelta(minutes=30)

    return (
        arrival_start.strftime("%I:%M %p"),
        arrival_end.strftime("%I:%M %p"),
    )


def calc_wait_time(
    your_token: int,
    current_calling_token: int,
    avg_consult_time: int,
) -> tuple[int, int]:
    """
    Calculate remaining patients and approximate wait time.

    Formula (per spec):
        Remaining = your_token - current_calling_token
        Wait      = Remaining × avg_consult_time

    Returns:
        (remaining_patients, wait_minutes)  — both ≥ 0
    """
    remaining = max(0, your_token - current_calling_token)
    wait_minutes = remaining * avg_consult_time
    return remaining, wait_minutes


def sanitise_phone(number: str) -> str:
    """
    Strip all non-digit characters and leading '+' from a phone number.
    WhatsApp numbers must be digits only with country code.

    Example: "+91 98765 43210" → "919876543210"
    """
    return "".join(c for c in number if c.isdigit())
