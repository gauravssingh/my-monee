"""In-process background worker & periodic scheduler."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from mymonee.config import Settings, get_settings
from mymonee.db.models import SyncState, utcnow
from mymonee.db.session import get_session_factory
from mymonee.ingestion.gmail.oauth import is_connected
from mymonee.ingestion.pipeline import gmail_sync_lock, run_ingestion_pipeline
from mymonee.services.backup import get_rolling_snapshot_status, refresh_rolling_snapshot
from mymonee.services.reconciliation import run_full_reconciliation

logger = logging.getLogger(__name__)

AUTO_SYNC_STATE_KEY = "gmail.auto_sync_enabled"


def get_gmail_auto_sync_preference(session: Session, settings: Settings) -> bool:
    """Return the persisted Gmail auto-sync toggle, falling back to config default."""
    row = session.get(SyncState, AUTO_SYNC_STATE_KEY)
    if row is not None and row.value is not None:
        normalized = row.value.strip().lower()
        if normalized in {"true", "1", "yes", "on"}:
            return True
        if normalized in {"false", "0", "no", "off"}:
            return False
    return settings.gmail.auto_sync_enabled


def set_gmail_auto_sync_preference(session: Session, enabled: bool) -> bool:
    """Persist the Gmail auto-sync toggle in SQLite SyncState."""
    value = "true" if enabled else "false"
    row = session.get(SyncState, AUTO_SYNC_STATE_KEY)
    if row is None:
        session.add(SyncState(key=AUTO_SYNC_STATE_KEY, value=value, extra_json={}))
    else:
        row.value = value
        row.updated_at = utcnow()
    session.flush()
    return enabled


def is_gmail_auto_sync_active(session: Session, settings: Settings) -> bool:
    """True when scheduler, Gmail integration, and the user auto-sync toggle are all enabled."""
    return (
        settings.scheduler.enabled
        and settings.gmail.enabled
        and get_gmail_auto_sync_preference(session, settings)
    )


class BackgroundScheduler:
    """Lightweight in-process periodic task scheduler."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        initial_delay_seconds: float = 30.0,
    ) -> None:
        self.settings = settings or get_settings()
        self._initial_delay_seconds = max(0.0, initial_delay_seconds)
        self._running = False
        self._task: asyncio.Task[None] | None = None
        self._last_gmail_sync_attempt: float | None = None
        self._last_rolling_snapshot_attempt: float | None = None

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info(
            "Background scheduler started (maintenance: %d min, gmail_auto_sync: %s every %d min)",
            self.settings.scheduler.interval_minutes,
            self.settings.gmail.enabled and self.settings.gmail.auto_sync_enabled,
            self.settings.gmail.auto_sync_interval_minutes,
        )

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("Background scheduler stopped gracefully")

    async def _run_loop(self) -> None:
        interval_secs = max(60, self.settings.scheduler.interval_minutes * 60)
        if self._initial_delay_seconds > 0:
            try:
                await asyncio.sleep(self._initial_delay_seconds)
            except asyncio.CancelledError:
                return

        while self._running:
            try:
                await self._run_periodic_jobs()
            except Exception as e:
                logger.error("Error during periodic scheduler run: %s", e)

            try:
                await asyncio.sleep(interval_secs)
            except asyncio.CancelledError:
                break

    def _gmail_sync_due(self, now_monotonic: float) -> bool:
        gmail_cfg = self.settings.gmail
        if not gmail_cfg.enabled:
            return False

        interval_secs = max(60, gmail_cfg.auto_sync_interval_minutes * 60)
        session_factory = get_session_factory()
        with session_factory() as session:
            if not get_gmail_auto_sync_preference(session, self.settings):
                return False

            if self._last_gmail_sync_attempt is not None:
                return (now_monotonic - self._last_gmail_sync_attempt) >= interval_secs

            last_sync = session.get(SyncState, "gmail.last_sync_at")
            if last_sync and last_sync.value:
                try:
                    last_dt = datetime.fromisoformat(last_sync.value)
                    if last_dt.tzinfo is None:
                        last_dt = last_dt.replace(tzinfo=UTC)
                    elapsed = (utcnow() - last_dt).total_seconds()
                    if elapsed < interval_secs:
                        return False
                except ValueError:
                    logger.debug(
                        "Invalid gmail.last_sync_at watermark %r; running sync", last_sync.value
                    )
        return True

    def _run_gmail_sync_once_sync(self) -> str:
        """Execute one guarded incremental Gmail sync in a worker thread.

        Returns one of: ``"not_connected"``, ``"busy"``, ``"error"``, or the
        pipeline run status (``"success"`` / ``"partial"`` / ``"failed"``).
        """
        if not is_connected(self.settings):
            logger.debug("Skipping scheduled Gmail sync: Gmail is not connected")
            return "not_connected"

        if not gmail_sync_lock.acquire(blocking=False):
            logger.info("Skipping scheduled Gmail sync: another sync is already in progress")
            return "busy"

        session_factory = get_session_factory()
        session = session_factory()
        try:
            result = run_ingestion_pipeline(session, self.settings)
            session.commit()
            logger.info(
                "Scheduled Gmail sync finished [%s]: discovered=%d extracted=%d duplicated=%d",
                result.status,
                result.emails_discovered,
                result.transactions_extracted,
                result.transactions_duplicated,
            )
            return str(result.status)
        except Exception:
            session.rollback()
            logger.exception("Scheduled Gmail sync failed")
            return "error"
        finally:
            session.close()
            gmail_sync_lock.release()

    def _run_reconciliation_sync(self) -> None:
        session_factory = get_session_factory()
        with session_factory() as session:
            try:
                run_full_reconciliation(session)
            except Exception as e:
                logger.warning("Periodic reconciliation error: %s", e)

    def _rolling_snapshot_due(self, now_monotonic: float) -> bool:
        backup_cfg = self.settings.backup
        if not backup_cfg.rolling_snapshot_enabled:
            return False
        if not self.settings.database_path().exists():
            return False

        interval_secs = max(300, backup_cfg.rolling_snapshot_interval_minutes * 60)
        if self._last_rolling_snapshot_attempt is not None:
            return (now_monotonic - self._last_rolling_snapshot_attempt) >= interval_secs

        status = get_rolling_snapshot_status(self.settings)
        updated_at = status.get("updated_at")
        if status.get("exists") and updated_at:
            try:
                last_dt = datetime.fromisoformat(str(updated_at))
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=UTC)
                if (utcnow() - last_dt).total_seconds() < interval_secs:
                    return False
            except ValueError:
                pass
        return True

    def _run_rolling_snapshot_sync(self) -> bool:
        try:
            meta = refresh_rolling_snapshot(self.settings)
            logger.info(
                "Updated rolling SQLite snapshot %s (%d bytes)",
                meta["filename"],
                meta["size_bytes"],
            )
            return True
        except Exception as e:
            logger.warning("Periodic rolling SQLite snapshot failed: %s", e)
            return False

    async def _run_periodic_jobs(self) -> None:
        logger.debug("Executing scheduled maintenance tasks…")
        now_monotonic = time.monotonic()
        due = await asyncio.to_thread(self._gmail_sync_due, now_monotonic)
        if due:
            outcome = await asyncio.to_thread(self._run_gmail_sync_once_sync)
            if outcome != "not_connected":
                self._last_gmail_sync_attempt = time.monotonic()

        await asyncio.to_thread(self._run_reconciliation_sync)

        if await asyncio.to_thread(
            self._rolling_snapshot_due, time.monotonic()
        ) and await asyncio.to_thread(self._run_rolling_snapshot_sync):
            self._last_rolling_snapshot_attempt = time.monotonic()


_global_scheduler: BackgroundScheduler | None = None


def get_scheduler(settings: Settings | None = None) -> BackgroundScheduler:
    global _global_scheduler
    if _global_scheduler is None:
        _global_scheduler = BackgroundScheduler(settings)
    return _global_scheduler
