"""Tests for hourly Gmail auto-refresh and sync concurrency guard."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from mymonee.app import create_app
from mymonee.config import Settings, load_settings
from mymonee.db.models import SyncState, utcnow
from mymonee.db.session import get_session_factory, init_db
from mymonee.ingestion.pipeline import PipelineResult, gmail_sync_lock
from mymonee.scheduler.worker import BackgroundScheduler


def _test_settings(
    tmp_path: Path,
    *,
    scheduler_enabled: bool = True,
    auto_sync_enabled: bool = True,
    auto_sync_interval_minutes: int = 60,
) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings.model_validate(
        {
            "app": {"data_dir": str(data_dir)},
            "database": {"path": str(data_dir / "test.db")},
            "scheduler": {"enabled": scheduler_enabled, "interval_minutes": 15},
            "gmail": {
                "enabled": True,
                "auto_sync_enabled": auto_sync_enabled,
                "auto_sync_interval_minutes": auto_sync_interval_minutes,
            },
        }
    )


def test_default_yaml_enables_hourly_gmail_auto_sync(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MYMONEE_DATA_DIR", str(tmp_path / "data"))
    settings = load_settings()
    assert settings.scheduler.enabled is True
    assert settings.gmail.auto_sync_enabled is True
    assert settings.gmail.auto_sync_interval_minutes == 60


def test_scheduler_runs_gmail_sync_and_enforces_hourly_interval(tmp_path: Path) -> None:
    settings = _test_settings(tmp_path)
    init_db(settings)
    scheduler = BackgroundScheduler(settings, initial_delay_seconds=0)
    calls: list[Settings] = []

    def _fake_pipeline(session, cfg, **_kwargs):
        calls.append(cfg)
        return PipelineResult(run_id="run-1", status="success")

    with (
        patch("mymonee.scheduler.worker.is_connected", return_value=True),
        patch("mymonee.scheduler.worker.run_ingestion_pipeline", side_effect=_fake_pipeline),
        patch("mymonee.scheduler.worker.run_full_reconciliation"),
    ):
        asyncio.run(scheduler._run_periodic_jobs())
        assert len(calls) == 1

        # Subsequent 15-minute maintenance tick within the hour must not re-sync Gmail.
        asyncio.run(scheduler._run_periodic_jobs())
        assert len(calls) == 1

        # Once 60+ minutes have elapsed, the next tick triggers another incremental sync.
        assert scheduler._last_gmail_sync_attempt is not None
        scheduler._last_gmail_sync_attempt -= 3601
        asyncio.run(scheduler._run_periodic_jobs())
        assert len(calls) == 2


def test_scheduler_respects_recent_last_sync_at_after_restart(tmp_path: Path) -> None:
    settings = _test_settings(tmp_path)
    init_db(settings)
    factory = get_session_factory()

    with factory() as session:
        session.add(
            SyncState(
                key="gmail.last_sync_at",
                value=(utcnow() - timedelta(minutes=10)).isoformat(),
            )
        )
        session.commit()

    scheduler = BackgroundScheduler(settings, initial_delay_seconds=0)
    calls = 0

    def _fake_pipeline(session, cfg, **_kwargs):
        nonlocal calls
        calls += 1
        return PipelineResult(run_id="run-2", status="success")

    with (
        patch("mymonee.scheduler.worker.is_connected", return_value=True),
        patch("mymonee.scheduler.worker.run_ingestion_pipeline", side_effect=_fake_pipeline),
        patch("mymonee.scheduler.worker.run_full_reconciliation"),
    ):
        asyncio.run(scheduler._run_periodic_jobs())
        assert calls == 0

        with factory() as session:
            row = session.get(SyncState, "gmail.last_sync_at")
            assert row is not None
            row.value = (utcnow() - timedelta(minutes=65)).isoformat()
            session.commit()

        asyncio.run(scheduler._run_periodic_jobs())
        assert calls == 1


def test_scheduler_skips_when_disconnected_or_disabled(tmp_path: Path) -> None:
    settings = _test_settings(tmp_path)
    init_db(settings)
    scheduler = BackgroundScheduler(settings, initial_delay_seconds=0)

    with (
        patch("mymonee.scheduler.worker.is_connected", return_value=False),
        patch("mymonee.scheduler.worker.run_ingestion_pipeline") as mock_pipeline,
        patch("mymonee.scheduler.worker.run_full_reconciliation"),
    ):
        asyncio.run(scheduler._run_periodic_jobs())
        mock_pipeline.assert_not_called()
        assert scheduler._last_gmail_sync_attempt is None

    disabled_settings = _test_settings(tmp_path, auto_sync_enabled=False)
    disabled_scheduler = BackgroundScheduler(disabled_settings, initial_delay_seconds=0)
    with (
        patch("mymonee.scheduler.worker.is_connected", return_value=True),
        patch("mymonee.scheduler.worker.run_ingestion_pipeline") as mock_pipeline,
        patch("mymonee.scheduler.worker.run_full_reconciliation"),
    ):
        asyncio.run(disabled_scheduler._run_periodic_jobs())
        mock_pipeline.assert_not_called()


def test_sync_lock_prevents_overlapping_manual_and_scheduled_sync(tmp_path: Path) -> None:
    settings = _test_settings(tmp_path, scheduler_enabled=False)
    app = create_app(settings)
    client = TestClient(app)
    scheduler = BackgroundScheduler(settings, initial_delay_seconds=0)

    assert gmail_sync_lock.acquire(blocking=False)
    try:
        with (
            patch("mymonee.scheduler.worker.is_connected", return_value=True),
            patch("mymonee.api.routes.gmail.is_connected", return_value=True),
            patch("mymonee.scheduler.worker.run_ingestion_pipeline") as mock_sched_pipeline,
            patch("mymonee.api.routes.gmail.run_ingestion_pipeline") as mock_api_pipeline,
        ):
            outcome = scheduler._run_gmail_sync_once_sync()
            assert outcome == "busy"
            mock_sched_pipeline.assert_not_called()

            resp = client.post("/api/gmail/sync")
            assert resp.status_code == 409
            assert "already in progress" in resp.json()["detail"].lower()
            mock_api_pipeline.assert_not_called()
    finally:
        gmail_sync_lock.release()


def test_status_endpoints_expose_auto_sync_configuration(tmp_path: Path) -> None:
    settings = _test_settings(tmp_path, scheduler_enabled=False)
    app = create_app(settings)
    client = TestClient(app)

    with (
        patch("mymonee.api.routes.gmail.is_connected", return_value=False),
        patch("mymonee.api.routes.system.is_connected", return_value=False),
    ):
        gmail_resp = client.get("/api/gmail/status")
        assert gmail_resp.status_code == 200
        gmail_data = gmail_resp.json()
        assert gmail_data["auto_sync_enabled"] is False
        assert gmail_data["auto_sync_interval_minutes"] == 60

        sys_resp = client.get("/api/system/status")
        assert sys_resp.status_code == 200
        sys_app = sys_resp.json()["app"]
        assert sys_app["scheduler_enabled"] is False
        assert sys_app["scheduler_interval_minutes"] == 15
        assert sys_app["gmail_auto_sync_enabled"] is False
        assert sys_app["gmail_auto_sync_interval_minutes"] == 60


def test_patch_auto_sync_toggle_persists_and_controls_scheduler(tmp_path: Path) -> None:
    settings = _test_settings(tmp_path, scheduler_enabled=True, auto_sync_enabled=True)
    app = create_app(settings)
    client = TestClient(app)
    scheduler = BackgroundScheduler(settings, initial_delay_seconds=0)

    with (
        patch("mymonee.api.routes.gmail.is_connected", return_value=False),
        patch("mymonee.api.routes.system.is_connected", return_value=False),
    ):
        # Default from config is enabled
        initial = client.get("/api/gmail/status").json()
        assert initial["auto_sync_enabled"] is True
        assert initial["auto_sync_preference"] is True

        # Toggle off via Settings API
        off_resp = client.patch("/api/gmail/auto-sync", json={"enabled": False})
        assert off_resp.status_code == 200
        assert off_resp.json()["auto_sync_enabled"] is False
        assert off_resp.json()["auto_sync_preference"] is False

        assert client.get("/api/gmail/status").json()["auto_sync_enabled"] is False
        assert client.get("/api/system/status").json()["app"]["gmail_auto_sync_enabled"] is False

    # Scheduler must honor the persisted toggle without restart
    with (
        patch("mymonee.scheduler.worker.is_connected", return_value=True),
        patch("mymonee.scheduler.worker.run_ingestion_pipeline") as mock_pipeline,
        patch("mymonee.scheduler.worker.run_full_reconciliation"),
    ):
        asyncio.run(scheduler._run_periodic_jobs())
        mock_pipeline.assert_not_called()

    with (
        patch("mymonee.api.routes.gmail.is_connected", return_value=False),
        patch("mymonee.api.routes.system.is_connected", return_value=False),
    ):
        # Toggle back on
        on_resp = client.patch("/api/gmail/auto-sync", json={"enabled": True})
        assert on_resp.status_code == 200
        assert on_resp.json()["auto_sync_enabled"] is True
        assert on_resp.json()["auto_sync_preference"] is True
        assert client.get("/api/gmail/status").json()["auto_sync_enabled"] is True
        assert client.get("/api/system/status").json()["app"]["gmail_auto_sync_enabled"] is True

    with (
        patch("mymonee.scheduler.worker.is_connected", return_value=True),
        patch(
            "mymonee.scheduler.worker.run_ingestion_pipeline",
            return_value=PipelineResult(run_id="run-toggle", status="success"),
        ) as mock_pipeline,
        patch("mymonee.scheduler.worker.run_full_reconciliation"),
    ):
        asyncio.run(scheduler._run_periodic_jobs())
        mock_pipeline.assert_called_once()
