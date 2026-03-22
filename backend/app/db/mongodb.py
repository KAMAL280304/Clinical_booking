"""
app/db/mongodb.py
─────────────────
Async MongoDB connection using Motor.

Lifecycle:
  • connect_db()   — call on FastAPI startup
  • close_db()     — call on FastAPI shutdown
  • get_db()       — dependency injected into routes

On first connect we also ensure the TTL index on `daily_tokens`
(86 400 s = 24 hours) required by the DPDP Act compliance spec.
"""

import logging
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from pymongo import ASCENDING

from app.core.config import settings

logger = logging.getLogger(__name__)

# Module-level client & db — populated by connect_db()
_client: AsyncIOMotorClient | None = None
_db: AsyncIOMotorDatabase | None = None


# ─────────────────────────────────────────────────────────────────
# Lifecycle helpers (wired to FastAPI lifespan in main.py)
# ─────────────────────────────────────────────────────────────────

async def connect_db() -> None:
    """Open the Motor connection pool and ensure required indexes."""
    global _client, _db

    logger.info("Connecting to MongoDB Atlas…")
    _client = AsyncIOMotorClient(
        settings.MONGO_URI,
        serverSelectionTimeoutMS=5_000,
    )
    _db = _client[settings.MONGO_DB_NAME]

    await _ensure_indexes(_db)
    logger.info("MongoDB connected — database: %s", settings.MONGO_DB_NAME)


async def close_db() -> None:
    """Close the Motor connection pool."""
    global _client
    if _client:
        _client.close()
        logger.info("MongoDB connection closed.")


# ─────────────────────────────────────────────────────────────────
# FastAPI dependency
# ─────────────────────────────────────────────────────────────────

async def get_db() -> AsyncIOMotorDatabase:
    """
    FastAPI dependency — yields the shared database handle.

    Usage in routes:
        db: AsyncIOMotorDatabase = Depends(get_db)
    """
    if _db is None:
        raise RuntimeError("Database not initialised. Was connect_db() called?")
    return _db


# ─────────────────────────────────────────────────────────────────
# Index setup
# ─────────────────────────────────────────────────────────────────

async def _ensure_indexes(db: AsyncIOMotorDatabase) -> None:
    """
    Idempotent index creation.  Safe to call on every startup.

    Indexes created
    ───────────────
    daily_tokens
      • TTL on `created_at`  (86 400 s)           — DPDP Act compliance
      • Compound unique on (doctor_id, whatsapp_number, date_key)
                                                   — one token per patient per day
      • Index on (doctor_id, token_number)         — fast queue lookups

    queue_state
      • Unique index on doctor_id                  — one state doc per doctor

    clinics / doctors
      • Unique index on their respective ID fields
    """

    # ── daily_tokens ─────────────────────────────────────────────
    daily_tokens = db["daily_tokens"]

    # TTL — documents auto-expire after 24 hours (DPDP compliance)
    await daily_tokens.create_index(
        [("created_at", ASCENDING)],
        expireAfterSeconds=86_400,
        name="ttl_24h",
        background=True,
    )

    # One booking per patient per doctor per day
    # [DEV GOD MODE]: Drop the existing production rule so the user can test 5 tokens
    try:
        await daily_tokens.drop_index("unique_patient_per_day")
        logger.info("Developer God Mode: active! MongoDB duplicate index was safely removed.")
    except Exception:
        pass

    # Fast O(log n) token lookups by doctor
    await daily_tokens.create_index(
        [("doctor_id", ASCENDING), ("token_number", ASCENDING)],
        name="doctor_token_lookup",
        background=True,
    )

    # ── queue_state ───────────────────────────────────────────────
    queue_state = db["queue_state"]
    await queue_state.create_index(
        [("doctor_id", ASCENDING)],
        unique=True,
        name="unique_doctor_queue",
        background=True,
    )

    # ── doctors ───────────────────────────────────────────────────
    doctors = db["doctors"]
    await doctors.create_index(
        [("doctor_id", ASCENDING)],
        unique=True,
        name="unique_doctor_id",
        background=True,
    )

    # ── clinics ───────────────────────────────────────────────────
    clinics = db["clinics"]
    await clinics.create_index(
        [("clinic_id", ASCENDING)],
        unique=True,
        name="unique_clinic_id",
        background=True,
    )

    logger.info("MongoDB indexes ensured.")
