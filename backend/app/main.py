"""
app/main.py
────────────
FastAPI application entry point.

Wires together:
  • DB lifecycle (connect / close via lifespan context manager)
  • All routers (webhook, queue, patient)
  • TTL index on sessions collection (1-hour patient flow sessions)
  • CORS middleware (for nurse dashboard frontend)
  • Health-check endpoint

Run locally:
    cd backend
    uvicorn app.main:app --reload --port 8000
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pymongo import ASCENDING

from app.core.config import settings
from app.db.mongodb import connect_db, close_db, get_db
from app.routes import webhook, queue, patient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────
# Lifespan: startup and shutdown
# ─────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    FastAPI lifespan context manager.
    Replaces deprecated @app.on_event("startup/shutdown").
    """
    # ── STARTUP ──────────────────────────────────────────────────
    logger.info("Starting Chennai Quick Queue backend…")
    await connect_db()

    # Ensure TTL index on sessions collection (1-hour patient flow sessions)
    # This is separate from the daily_tokens TTL (handled in mongodb.py)
    from app.db.mongodb import _db
    if _db is not None:
        await _db["sessions"].create_index(
            [("expires_at", ASCENDING)],
            expireAfterSeconds=0,   # expire at the datetime value stored in expires_at
            name="ttl_sessions",
            background=True,
        )
        logger.info("Sessions TTL index ensured.")

    logger.info(
        "Quick Queue API ready | env=%s | db=%s",
        settings.APP_ENV,
        settings.MONGO_DB_NAME,
    )

    yield  # ← application runs here

    # ── SHUTDOWN ─────────────────────────────────────────────────
    logger.info("Shutting down Chennai Quick Queue backend…")
    await close_db()


# ─────────────────────────────────────────────────────────────────
# App instance
# ─────────────────────────────────────────────────────────────────

app = FastAPI(
    title="Chennai Quick Queue API",
    description=(
        "WhatsApp-based live queue management system for Chennai clinics.\n\n"
        "**Key features:**\n"
        "- Fully button-driven WhatsApp UX (no NLP)\n"
        "- Nurse-controlled NEXT / SKIP / RECALL\n"
        "- 5-patient and next-in-line WhatsApp alerts\n"
        "- DPDP Act compliance (24-hour TTL on all patient data)\n"
        "- English and Tamil language support"
    ),
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",       # Swagger UI
    redoc_url="/redoc",     # ReDoc UI
)


# ─────────────────────────────────────────────────────────────────
# CORS — allows the nurse dashboard frontend to call the API
# ─────────────────────────────────────────────────────────────────

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],        # Tighten to your Render domain in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─────────────────────────────────────────────────────────────────
# Routers
# ─────────────────────────────────────────────────────────────────

app.include_router(webhook.router)   # GET/POST /webhook
app.include_router(queue.router)     # POST /queue/next|skip|recall  GET /queue/list/{id}
app.include_router(patient.router)   # POST /patient/book|status|cancel


# ─────────────────────────────────────────────────────────────────
# Health check
# ─────────────────────────────────────────────────────────────────

@app.get("/health", tags=["Health"])
async def health_check():
    """
    Simple health check endpoint.
    Used by Render.com to verify the service is running.
    """
    return {
        "status": "ok",
        "service": "Chennai Quick Queue API",
        "version": "1.0.0",
        "environment": settings.APP_ENV,
    }


@app.get("/", tags=["Health"])
async def root():
    """Root redirect to docs."""
    return {
        "message": "Chennai Quick Queue API is running.",
        "docs": "/docs",
        "health": "/health",
    }
