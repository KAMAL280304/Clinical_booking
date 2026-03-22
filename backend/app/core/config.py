"""
app/core/config.py
──────────────────
Centralised settings loaded from the .env file via pydantic-settings.
All other modules must import `settings` from here — never read
environment variables directly.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # ── MongoDB ───────────────────────────────────────────────────
    MONGO_URI: str
    MONGO_DB_NAME: str = "quickqueue"

    # ── WhatsApp Cloud API ────────────────────────────────────────
    WHATSAPP_ACCESS_TOKEN: str
    WHATSAPP_PHONE_NUMBER_ID: str
    WHATSAPP_VERIFY_TOKEN: str

    # ── App ───────────────────────────────────────────────────────
    APP_ENV: str = "development"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


# Singleton — import this everywhere
settings = Settings()
