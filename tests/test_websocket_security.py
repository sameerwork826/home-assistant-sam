import asyncio
import inspect
import logging
from urllib.parse import urlsplit
from unittest.mock import AsyncMock, MagicMock

import pytest
import websockets
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import cloud.app as cloud_app_module
import windows_agent.api_client as api_client_module
from cloud.alexa_handler import AlexaSkillHandler
from cloud.config import get_cloud_config
from windows_agent.api_client import AgentApiClient


@pytest.fixture
def websocket_test_app(
    monkeypatch,
    secure_cloud_config,
    memory_db,
    queue_manager,
    command_broker,
):
    previous_overrides = cloud_app_module.app.dependency_overrides.copy()
    monkeypatch.setattr(
        cloud_app_module,
        "get_services",
        lambda: (
            memory_db,
            queue_manager,
            command_broker,
            AlexaSkillHandler(command_broker),
        ),
    )
    cloud_app_module.app.dependency_overrides[get_cloud_config] = (
        lambda: secure_cloud_config
    )
    yield cloud_app_module.app
    cloud_app_module.app.dependency_overrides.clear()
    cloud_app_module.app.dependency_overrides.update(previous_overrides)


def test_websocket_accepts_authorization_header_and_agent_id(
    websocket_test_app, secure_cloud_config
):
    token = secure_cloud_config.agent_auth_token
    with TestClient(websocket_test_app) as client:
        with client.websocket_connect(
            "/ws/agent",
            headers={
                "Authorization": f"Bearer {token}",
                "X-Agent-ID": "agent-from-header",
            },
        ):
            _, _, broker, _ = cloud_app_module.get_services()
            assert "agent-from-header" in broker.active_websockets

        assert "agent-from-header" not in broker.active_websockets


@pytest.mark.parametrize(
    "path, authorization",
    [
        ("/ws/agent", "Bearer invalid-agent-token"),
        (
            "/ws/agent?token=test-agent-auth-token-with-strong-length",
            None,
        ),
    ],
)
def test_websocket_rejects_invalid_or_query_string_authentication(
    websocket_test_app, path, authorization, caplog
):
    headers = {"Authorization": authorization} if authorization else {}
    with caplog.at_level(logging.WARNING, logger="cloud_app"):
        with TestClient(websocket_test_app) as client:
            with pytest.raises(WebSocketDisconnect) as exc_info:
                with client.websocket_connect(path, headers=headers):
                    pass

    assert exc_info.value.code == 1008
    assert "test-agent-auth-token-with-strong-length" not in caplog.text


@pytest.mark.asyncio
async def test_agent_websocket_uses_header_without_token_query(
    test_agent_config, monkeypatch, caplog
):
    token = test_agent_config.auth_token
    calls = {}

    class FakeWebSocket:
        async def send(self, message):
            return None

        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

    class FakeConnection:
        async def __aenter__(self):
            return FakeWebSocket()

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    original_connect = websockets.connect

    def fake_connect(uri, **kwargs):
        calls["uri"] = uri
        calls["kwargs"] = kwargs
        return FakeConnection()

    fake_connect.__signature__ = inspect.signature(original_connect)
    monkeypatch.setattr(api_client_module.websockets, "connect", fake_connect)
    monkeypatch.setattr(
        api_client_module.WindowsSessionManager,
        "get_system_metrics",
        lambda: {},
    )
    client = AgentApiClient(test_agent_config, executor=MagicMock())

    with caplog.at_level(logging.INFO, logger="api_client"):
        await client.connect_and_listen_ws()
        await asyncio.sleep(0)

    assert urlsplit(calls["uri"]).query == ""
    header_arg = next(
        key
        for key in ("additional_headers", "extra_headers")
        if key in calls["kwargs"]
    )
    assert dict(calls["kwargs"][header_arg])["Authorization"] == f"Bearer {token}"
    assert token not in caplog.text


@pytest.mark.asyncio
async def test_agent_rejects_token_in_configured_websocket_url(test_agent_config):
    token = test_agent_config.auth_token
    test_agent_config.broker_ws_url = (
        f"wss://broker.example/ws/agent?token={token}"
    )
    client = AgentApiClient(test_agent_config, executor=MagicMock())

    with pytest.raises(ValueError, match="authentication query parameters") as exc_info:
        await client.connect_and_listen_ws()

    assert token not in str(exc_info.value)


@pytest.mark.asyncio
async def test_agent_reconnects_after_websocket_disconnect(
    test_agent_config, monkeypatch
):
    client = AgentApiClient(test_agent_config, executor=MagicMock())
    attempts = 0

    async def connect_then_stop():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("Connection refused")
        client.stop()

    poll = AsyncMock()
    monkeypatch.setattr(client, "connect_and_listen_ws", connect_then_stop)
    monkeypatch.setattr(client, "poll_commands_http", poll)
    client._reconnect_delay = 0

    await client.run()

    assert attempts == 2
    poll.assert_awaited_once()
