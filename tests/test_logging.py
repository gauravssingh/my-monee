from __future__ import annotations

import logging
from pathlib import Path

import pytest

from mymonee.config import AppConfig, DatabaseConfig, LoggingConfig, Settings
from mymonee.logging_setup import RedactingFilter, setup_logging


@pytest.mark.parametrize(
    "msg,absent,present",
    [
        (
            "Connecting with password: secretpassword123 and token: my_secret_token_abc",
            ["secretpassword123", "my_secret_token_abc"],
            ["[REDACTED]"],
        ),
        (
            "Transaction charged to card 4111 2222 3333 4444 on merchant POS",
            ["4111", "2222"],
            ["****-****-****-4444"],
        ),
        (
            "Authorization: Bearer ya29.a0AfH6SMBabc123456789 and Google key AIzaSyD9876543210123456789012345678",
            ["ya29.a0AfH6SMBabc123456789", "AIzaSyD9876543210123456789012345678"],
            ["[REDACTED_TOKEN]", "[REDACTED_API_KEY]"],
        ),
    ],
    ids=["credentials", "card_numbers", "bearer_and_api_keys"],
)
def test_redacting_filter_masks_secrets(msg: str, absent: list[str], present: list[str]) -> None:
    redactor = RedactingFilter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg=msg,
        args=(),
        exc_info=None,
    )
    assert redactor.filter(record) is True
    for secret in absent:
        assert secret not in record.msg
    for marker in present:
        assert marker in record.msg


def test_redacting_filter_fails_closed_on_formatting_error() -> None:
    redactor = RedactingFilter()
    # Missing 1 argument for 2 placeholders triggers TypeError in getMessage()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=40,
        msg="Secret token is %s and password is %s",
        args=("only_one_arg",),
        exc_info=None,
    )
    # Should not raise exception and should fail closed (redact rather than leaking raw record)
    assert redactor.filter(record) is True
    assert record.msg == "[redacted log record formatting error]"
    assert record.args == ()


def test_setup_logging_configuration(tmp_path: Path) -> None:
    log_file = tmp_path / "app.log"
    settings = Settings(
        app=AppConfig(data_dir=tmp_path),
        database=DatabaseConfig(filename="test.db"),
        logging=LoggingConfig(level="DEBUG", file=log_file),
    )

    setup_logging(settings)
    root = logging.getLogger()
    assert root.level == logging.DEBUG
    assert len(root.handlers) >= 2  # console + file

    test_logger = logging.getLogger("mymonee.test_logger")
    test_logger.debug("Debug message for testing")

    # Verify file was written
    assert log_file.exists()
    content = log_file.read_text(encoding="utf-8")
    assert "mymonee.test_logger" in content
    assert "Debug message for testing" in content


def test_setup_logging_env_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    settings = Settings(
        app=AppConfig(data_dir=tmp_path),
        database=DatabaseConfig(filename="test.db"),
        logging=LoggingConfig(level="DEBUG", file=tmp_path / "test.log"),
    )
    setup_logging(settings)
    root = logging.getLogger()
    assert root.level == logging.WARNING
