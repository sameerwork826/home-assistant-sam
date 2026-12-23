"""
Unit tests for authentication, authorization, and rate limiting.
"""

import logging
import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError
from cloud.auth import (
    verify_agent_token,
    SlidingWindowRateLimiter,
    rate_limiter,
)
from cloud.config import CloudConfig
from cloud.logging_config import setup_logger, CloudSensitiveFilter
from windows_agent.logging_config import SensitiveDataFilter


def test_verify_agent_token_valid(secure_cloud_config):
    """Valid bearer token succeeds."""
    creds = HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials="test-agent-auth-token-with-strong-length",
    )

    agent_id = verify_agent_token(
        credentials=creds, request=None, config=secure_cloud_config
    )
    assert agent_id == "windows-laptop-primary"


def test_verify_agent_token_invalid(secure_cloud_config):
    """Invalid token raises 403 Forbidden."""
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="wrong-token")

    with pytest.raises(HTTPException) as exc_info:
        verify_agent_token(
            credentials=creds, request=None, config=secure_cloud_config
        )
    assert exc_info.value.status_code == 403


def test_verify_agent_token_missing(secure_cloud_config):
    """Missing credentials raise 401 Unauthorized."""
    with pytest.raises(HTTPException) as exc_info:
        verify_agent_token(
            credentials=None, request=None, config=secure_cloud_config
        )
    assert exc_info.value.status_code == 401


def test_cloud_config_requires_security_credentials(monkeypatch):
    for variable in [
        "AGENT_AUTH_TOKEN",
        "ALEXA_SKILL_ID",
        "DASHBOARD_USERNAME",
        "DASHBOARD_PASSWORD",
    ]:
        monkeypatch.delenv(variable, raising=False)

    with pytest.raises(ValidationError) as exc_info:
        CloudConfig(_env_file=None)
    message = str(exc_info.value)
    assert "AGENT_AUTH_TOKEN" in message
    assert "ALEXA_SKILL_ID" in message
    assert "DASHBOARD_USERNAME" in message
    assert "DASHBOARD_PASSWORD" in message


def test_cloud_config_enables_signature_verification_by_default(
    monkeypatch,
):
    monkeypatch.delenv("ALEXA_VERIFY_SIGNATURE", raising=False)
    config = CloudConfig(
        _env_file=None,
        AGENT_AUTH_TOKEN="test-agent-auth-token-with-strong-length",
        ALEXA_SKILL_ID="amzn1.ask.skill.test-skill-1234",
        DASHBOARD_USERNAME="test-operator",
        DASHBOARD_PASSWORD="test-dashboard-password-long-enough",
    )

    assert config.alexa_verify_signature is True


@pytest.mark.parametrize(
    "overrides",
    [
        {"AGENT_AUTH_TOKEN": "development-secret-token"},
        {"AGENT_AUTH_TOKEN": "x" * 40},
        {"AGENT_AUTH_TOKEN": "ä" * 40},
        {"ALEXA_VERIFY_SIGNATURE": False},
        {"ALEXA_SKILL_ID": "amzn1.ask.skill.YOUR_SKILL_ID_HERE"},
        {"DASHBOARD_USERNAME": "admin"},
        {"DASHBOARD_PASSWORD": "admin"},
        {"DASHBOARD_PASSWORD": "P" * 24},
    ],
)
def test_cloud_config_rejects_unsafe_security_settings(
    overrides,
):
    settings = {
        "AGENT_AUTH_TOKEN": "test-agent-auth-token-with-strong-length",
        "ALEXA_SKILL_ID": "amzn1.ask.skill.test-skill-1234",
        "ALEXA_VERIFY_SIGNATURE": True,
        "DASHBOARD_USERNAME": "test-operator",
        "DASHBOARD_PASSWORD": "test-dashboard-password-long-enough",
    }
    settings.update(overrides)

    with pytest.raises(ValidationError) as exc_info:
        CloudConfig(_env_file=None, **settings)

    assert "test-agent-auth-token-with-strong-length" not in str(exc_info.value)


def test_agent_config_rejects_missing_or_development_token(monkeypatch):
    from windows_agent.config import AgentConfig

    monkeypatch.setenv("AGENT_AUTH_TOKEN", "")
    with pytest.raises(ValueError, match="AGENT_AUTH_TOKEN is required"):
        AgentConfig()

    monkeypatch.setenv("AGENT_AUTH_TOKEN", "development-secret-token")
    with pytest.raises(ValidationError) as exc_info:
        AgentConfig()
    assert "development-secret-token" not in str(exc_info.value)


def test_sliding_window_rate_limiter():
    """Rate limiter allows bursts up to max, then throttles."""
    limiter = SlidingWindowRateLimiter(max_requests=5, window_seconds=10.0)
    client_ip = "192.168.1.100"

    # First 5 calls allowed immediately (no 60-second wait between calls)
    for _ in range(5):
        assert limiter.is_allowed(client_ip)

    # 6th call should be blocked
    assert not limiter.is_allowed(client_ip)


def test_sensitive_data_filter_masks_tokens():
    """Filter redacts bearer tokens and secrets from log messages."""
    filter_obj = CloudSensitiveFilter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="Connecting with Bearer supersecrettoken12345678 to broker",
        args=(),
        exc_info=None,
    )
    filter_obj.filter(record)
    assert "supersecrettoken" not in record.msg
    assert "[REDACTED]" in record.msg


def test_sensitive_data_filter_masks_query_tokens():
    filter_obj = CloudSensitiveFilter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="wss://broker.example/ws/agent?token=supersecrettoken123456",
        args=(),
        exc_info=None,
    )
    filter_obj.filter(record)
    assert "supersecrettoken" not in record.msg
    assert "[REDACTED]" in record.msg


@pytest.mark.parametrize(
    "filter_type",
    [CloudSensitiveFilter, SensitiveDataFilter],
)
@pytest.mark.parametrize(
    "message",
    ["Auth token: %s", "Authorization: %s", "URL token=%s"],
)
def test_log_filters_redact_tokens_in_formatted_arguments(filter_type, message):
    filter_obj = filter_type()
    token = "formatted-secret-token-value"
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg=message,
        args=(token,),
        exc_info=None,
    )

    filter_obj.filter(record)

    assert token not in record.getMessage()
    assert "[REDACTED]" in record.getMessage()


@pytest.mark.parametrize(
    "filter_type",
    [CloudSensitiveFilter, SensitiveDataFilter],
)
def test_log_filters_redact_sensitive_mapping_arguments(filter_type):
    filter_obj = filter_type()
    token = "mapping-secret-token-value"
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="Credentials: %(token)s",
        args=({"token": token},),
        exc_info=None,
    )

    filter_obj.filter(record)

    assert token not in record.getMessage()
    assert "[REDACTED]" in record.getMessage()
