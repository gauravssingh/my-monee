from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from mymonee.app import create_app
from mymonee.config import AppConfig, DatabaseConfig, LoggingConfig, Settings


def _test_settings(tmp_path: Path) -> Settings:
    return Settings(
        app=AppConfig(data_dir=tmp_path),
        database=DatabaseConfig(filename="test.db"),
        logging=LoggingConfig(file=tmp_path / "test.log"),
    )


def test_categories_seeded(tmp_path: Path) -> None:
    settings = _test_settings(tmp_path)
    app = create_app(settings)
    client = TestClient(app)
    cats = client.get("/api/overview/by-category")
    assert cats.status_code == 200
    names = {item["category"] for item in cats.json()["items"]}
    assert "Food" in names
    assert "Shopping" in names
