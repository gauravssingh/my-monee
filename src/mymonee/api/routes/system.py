"""System status API."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from mymonee.api.deps import db_session, settings_dep
from mymonee.config import Settings
from mymonee.ingestion.gmail.oauth import is_connected
from mymonee.scheduler.worker import is_gmail_auto_sync_active
from mymonee.services.dashboard import get_system_status

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/status")
def system_status(
    session: Session = Depends(db_session),
    settings: Settings = Depends(settings_dep),
) -> dict[str, Any]:
    summary = {
        "name": settings.app.name,
        "host": settings.app.host,
        "port": settings.app.port,
        "data_dir": str(settings.resolved_data_dir()),
        "database_path": str(settings.database_path()),
        "gmail_enabled": settings.gmail.enabled,
        "scheduler_enabled": settings.scheduler.enabled,
        "scheduler_interval_minutes": settings.scheduler.interval_minutes,
        "gmail_auto_sync_enabled": is_gmail_auto_sync_active(session, settings),
        "gmail_auto_sync_interval_minutes": settings.gmail.auto_sync_interval_minutes,
        "allow_external_ai": settings.privacy.allow_external_ai,
        "ai_enabled": settings.ai.enabled,
        "ai_provider": settings.ai.provider,
        "ai_model": settings.ai.model,
        "ai_fallback_models": settings.ai.fallback_models,
        "currency": settings.dashboard.default_currency,
        "upi_handles": settings.banking.upi_handles,
    }
    status = get_system_status(session, summary)
    status["gmail"]["connected"] = is_connected(settings)
    status["gmail"]["credentials_file"] = str(settings.gmail_credentials_path())
    status["gmail"]["credentials_file_present"] = settings.gmail_credentials_path().exists()
    return status
