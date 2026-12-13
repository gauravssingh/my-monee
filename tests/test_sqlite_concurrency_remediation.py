"""Regression tests for SQLite concurrency & Gmail throttling fixes."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.pool import NullPool

from mymonee.app import create_app
from mymonee.config import Settings
from mymonee.db.models import Category, CreditCardStatement, Transaction
from mymonee.db.session import get_engine, get_session_factory
from mymonee.services.ai.schemas import ClassificationResult
from mymonee.services.ai.service import get_ai_suggestion
from mymonee.services.transactions import exclude_as_non_transaction
from mymonee.statements.service import discover_statements_from_source


def _settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings.model_validate(
        {
            "app": {"data_dir": str(data_dir)},
            "database": {"path": str(data_dir / "test.db")},
            "gmail": {"enabled": False},
            "scheduler": {"enabled": False},
            "privacy": {"allow_external_ai": True},
            "ai": {
                "enabled": True,
                "provider": "openrouter",
                "model": "test-model",
            },
        }
    )


def test_engine_uses_null_pool_and_30s_busy_timeout(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _ = create_app(settings)
    engine = get_engine()
    assert isinstance(engine.pool, NullPool)

    with engine.connect() as conn:
        busy_timeout = conn.exec_driver_sql("PRAGMA busy_timeout").scalar()
        assert busy_timeout == 30000


def test_ai_suggestion_does_not_hold_snapshot_across_provider_call(
    tmp_path: Path, monkeypatch
) -> None:
    """Concurrent SQLite writes during AI HTTP call must not trigger SQLITE_BUSY_SNAPSHOT."""
    settings = _settings(tmp_path)
    _ = create_app(settings)
    factory = get_session_factory()

    with factory() as session:
        cat_id = session.scalar(select(Category.id))
        assert cat_id is not None

        tx_ai = Transaction(
            source="gmail",
            amount=420.0,
            currency="INR",
            direction="debit",
            transaction_type="purchase",
            merchant_raw="Swiggy",
            merchant_normalized="Swiggy",
            needs_review=True,
            transaction_date=datetime(2026, 12, 1, tzinfo=UTC),
        )
        tx_other = Transaction(
            source="gmail",
            amount=100.0,
            currency="INR",
            direction="debit",
            transaction_type="purchase",
            merchant_raw="Alert Noise",
            merchant_normalized="Alert Noise",
            needs_review=True,
            transaction_date=datetime(2026, 12, 1, tzinfo=UTC),
        )
        session.add_all([tx_ai, tx_other])
        session.commit()
        tx_ai_id = tx_ai.id
        tx_other_id = tx_other.id

    class _ConcurrentProvider:
        def classify_transaction(self, context, categories):
            # Simulate another request committing a write while external AI HTTP is in flight.
            with factory() as other_session:
                exclude_as_non_transaction(other_session, tx_other_id)
                other_session.commit()
            return ClassificationResult(
                category_id=cat_id,
                subcategory_id=None,
                confidence=0.92,
                signals=["test"],
            )

    monkeypatch.setattr(
        "mymonee.services.ai.service.get_ai_provider", lambda _settings: _ConcurrentProvider()
    )

    with factory() as session:
        resp = get_ai_suggestion(session, tx_ai_id, settings)
        assert resp.transaction_id == tx_ai_id
        assert resp.category_id == cat_id


def test_discover_statements_skips_known_and_stops_on_rate_limit(tmp_path: Path) -> None:
    """Already-discovered messages should be skipped before get_message, and 403 should stop early."""
    settings = _settings(tmp_path)
    _ = create_app(settings)
    factory = get_session_factory()

    with factory() as session:
        existing = CreditCardStatement(
            source_email_id="msg-known",
            source_attachment_id="att-1",
            issuer="HDFC",
            original_filename="hdfc.pdf",
            status="VALIDATED",
        )
        session.add(existing)
        session.commit()

    fetched: list[str] = []

    class _MockSource:
        def list_message_ids(self, query: str, *, max_results: int = 150) -> list[str]:
            return ["msg-known", "msg-throttled", "msg-never-reached"]

        def get_message(self, message_id: str) -> object:
            fetched.append(message_id)
            raise RuntimeError(
                'HttpError 403 returned "Quota exceeded ... reason: rateLimitExceeded"'
            )

    with factory() as session:
        results = discover_statements_from_source(session, _MockSource(), max_messages=50)
        assert results == []
        # msg-known was skipped; msg-throttled triggered stop; msg-never-reached was not fetched.
        assert fetched == ["msg-throttled"]
