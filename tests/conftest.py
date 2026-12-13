from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from mymonee.app import create_app
from mymonee.config import AppConfig, DatabaseConfig, GmailConfig, LoggingConfig, Settings
from mymonee.db.session import get_session_factory, init_db


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        app=AppConfig(data_dir=tmp_path),
        database=DatabaseConfig(filename="test.db"),
        logging=LoggingConfig(file=tmp_path / "test.log"),
    )


@pytest.fixture
def excluded_recipient_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure a sample excluded alias for recipient-filtering tests."""
    from mymonee.ingestion.gmail import client as gmail_client

    settings = Settings(gmail=GmailConfig(excluded_recipients=[r"\bjanedoe86@example\.com\b"]))
    monkeypatch.setattr(gmail_client, "get_settings", lambda: settings)


@pytest.fixture
def db_session(test_settings: Settings) -> Generator[Session, None, None]:
    init_db(test_settings)
    session_factory = get_session_factory(test_settings)
    with session_factory() as session:
        yield session


@pytest.fixture
def client(test_settings: Settings) -> TestClient:
    app = create_app(test_settings)
    return TestClient(app)
