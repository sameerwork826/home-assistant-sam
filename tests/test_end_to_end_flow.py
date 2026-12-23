"""
End-to-End Integration Tests.
Simulates the complete cycle:
Alexa Voice Request -> Verification -> Intent Mapping -> Enqueueing ->
Agent Delivery -> Execution in User Session -> Result Recording -> Response Speech.
Also verifies rapid command succession with no 60-second cooldown.
"""

import json
import time
import pytest
from fastapi import HTTPException
from httpx import AsyncClient, ASGITransport
import cloud.app as cloud_app_module
from cloud.app import app
from cloud.models import CommandStatus

TEST_AGENT_TOKEN = "integration-agent-token-with-strong-length"
TEST_SKILL_ID = "amzn1.ask.skill.test-skill-1234"
TEST_DASHBOARD_USERNAME = "integration-operator"
TEST_DASHBOARD_PASSWORD = "integration-dashboard-password-long"


@pytest.fixture(autouse=True)
def override_test_settings(monkeypatch, tmp_path):
    """Uses explicit test settings and mocks only the verified Alexa boundary."""
    test_db_file = str(tmp_path / "test_flow.db")
    monkeypatch.setenv("ALEXA_VERIFY_SIGNATURE", "true")
    monkeypatch.setenv("ALEXA_SKILL_ID", TEST_SKILL_ID)
    monkeypatch.setenv("AGENT_AUTH_TOKEN", TEST_AGENT_TOKEN)
    monkeypatch.setenv("DASHBOARD_USERNAME", TEST_DASHBOARD_USERNAME)
    monkeypatch.setenv("DASHBOARD_PASSWORD", TEST_DASHBOARD_PASSWORD)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{test_db_file}")

    import cloud.config
    import cloud.app

    async def verified_test_payload(request, raw_body, expected_skill_id):
        assert expected_skill_id == TEST_SKILL_ID
        return json.loads(raw_body)

    monkeypatch.setattr(cloud.app, "verify_alexa_request", verified_test_payload)
    cloud.config._config_instance = None
    cloud.app._db = None
    cloud.app._queue_manager = None
    cloud.app._broker = None
    cloud.app._alexa_handler = None


def _alexa_request(request_type, intent=None):
    request = {
        "type": request_type,
        "requestId": "request-response-test",
        "timestamp": "2026-10-20T14:00:00Z",
    }
    if intent is not None:
        request["intent"] = intent
    return {
        "version": "1.0",
        "session": {
            "new": request_type == "LaunchRequest",
            "sessionId": "session-response-test",
            "application": {"applicationId": TEST_SKILL_ID},
            "attributes": {},
        },
        "request": request,
    }


@pytest.mark.asyncio
async def test_alexa_launch_webhook_returns_valid_json_response():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/alexa", json=_alexa_request("LaunchRequest"))

    welcome = (
        "PC Commander online. Your workstation is connected and ready. "
        "I can launch applications, navigate websites, manage your computer, "
        "and check your system status. Just tell me what you need. "
        "Your command, my execution. What are we doing today?"
    )
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] == "application/json"
    assert response.json() == {
        "version": "1.0",
        "sessionAttributes": {},
        "response": {
            "outputSpeech": {"type": "PlainText", "text": welcome},
            "card": {
                "type": "Simple",
                "title": "PC Commander - Ready",
                "content": welcome,
            },
            "shouldEndSession": False,
            "reprompt": {
                "outputSpeech": {
                    "type": "PlainText",
                    "text": "What would you like me to do on your workstation?",
                }
            },
        },
    }


@pytest.mark.asyncio
async def test_alexa_intent_and_fallback_webhook_responses_are_valid():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        intent_response = await client.post(
            "/alexa",
            json=_alexa_request(
                "IntentRequest",
                {"name": "OpenChromeIntent", "slots": {}},
            ),
        )
        fallback_response = await client.post(
            "/alexa",
            json=_alexa_request(
                "IntentRequest",
                {"name": "AMAZON.FallbackIntent", "slots": {}},
            ),
        )

    for response in (intent_response, fallback_response):
        body = response.json()
        assert response.status_code == 200
        assert response.headers["content-type"].split(";")[0] == "application/json"
        assert body["version"] == "1.0"
        assert body["response"]["outputSpeech"]["type"] in {"PlainText", "SSML"}
        assert body["response"]["outputSpeech"].get("text") or body["response"]["outputSpeech"].get("ssml")
        assert isinstance(body["response"]["shouldEndSession"], bool)

    assert "can't reach your workstation" in intent_response.json()["response"]["outputSpeech"]["text"]
    fallback = fallback_response.json()["response"]
    assert fallback["outputSpeech"]["text"] == (
        "I didn't recognise that command. Tell me what you'd like me to do."
    )
    assert fallback["reprompt"]["outputSpeech"]["type"] == "PlainText"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_mode", ["exception", "invalid_shape", "serialization"])
async def test_alexa_webhook_returns_valid_error_response(monkeypatch, failure_mode):
    class BrokenAlexaHandler:
        async def handle_request(self, payload):
            if failure_mode == "exception":
                raise RuntimeError("internal processing details")
            if failure_mode == "invalid_shape":
                return {"version": "1.0", "response": {}}
            return {
                "version": "1.0",
                "response": {
                    "outputSpeech": {"type": "PlainText", "text": "hello"},
                    "shouldEndSession": True,
                },
                "unserializable": object(),
            }

    monkeypatch.setattr(
        cloud_app_module,
        "get_services",
        lambda: (None, None, None, BrokenAlexaHandler()),
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/alexa", json=_alexa_request("LaunchRequest"))

    body = response.json()
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] == "application/json"
    assert body["version"] == "1.0"
    assert body["response"]["outputSpeech"] == {
        "type": "PlainText",
        "text": "I couldn't process that request. Please try again.",
    }
    assert body["response"]["shouldEndSession"] is True
    assert "internal processing details" not in response.text


@pytest.mark.asyncio
async def test_alexa_webhook_preserves_signature_verification_rejections(monkeypatch):
    async def reject_request(*args, **kwargs):
        raise HTTPException(status_code=400, detail="Invalid signature")

    monkeypatch.setattr(cloud_app_module, "verify_alexa_request", reject_request)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/alexa", json=_alexa_request("LaunchRequest"))

    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid signature"}


@pytest.mark.asyncio
async def test_end_to_end_alexa_command_flow(mock_executor):
    """
    Simulates complete end-to-end command execution:
    1. Alexa POST request to /alexa
    2. Broker enqueues command
    3. Agent polls command from /api/v1/agent/poll
    4. Agent executes in user session
    5. Agent reports result to /api/v1/agent/result
    6. Verify final database state
    """
    transport = ASGITransport(app=app)
    headers = {
        "Authorization": f"Bearer {TEST_AGENT_TOKEN}",
        "X-Agent-ID": "windows-laptop-primary",
    }

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Step 0: Agent sends initial heartbeat
        hb_res = await client.post(
            "/api/v1/agent/heartbeat",
            json={"agent_id": "windows-laptop-primary", "metrics": {"os": "Windows 11"}},
            headers=headers,
        )
        assert hb_res.status_code == 200

        # Step 1: Alexa sends OpenChromeIntent
        alexa_payload = {
            "version": "1.0",
            "session": {"new": False, "sessionId": "sess-1", "attributes": {}},
            "request": {
                "type": "IntentRequest",
                "requestId": "req-1",
                "timestamp": "2026-10-20T14:00:00Z",
                "locale": "en-US",
                "intent": {"name": "OpenChromeIntent", "slots": {}},
            },
        }
        alexa_res = await client.post("/alexa", json=alexa_payload)
        assert alexa_res.status_code == 200
        alexa_json = alexa_res.json()
        assert "response" in alexa_json
        assert alexa_json["response"]["shouldEndSession"]

        # Step 2: Agent polls for pending commands
        poll_res = await client.get("/api/v1/agent/poll?agent_id=windows-laptop-primary", headers=headers)
        assert poll_res.status_code == 200
        commands = poll_res.json().get("commands", [])
        assert len(commands) == 1
        polled_cmd = commands[0]
        assert polled_cmd["command_id"] == "open_chrome"
        execution_id = polled_cmd["execution_id"]

        # Step 3: Agent executes command locally
        exec_res = mock_executor.dispatch(polled_cmd["command_id"], polled_cmd["parameters"])
        assert exec_res.success

        # Step 4: Agent reports execution outcome back to broker
        report_payload = {
            "execution_id": execution_id,
            "agent_id": "windows-laptop-primary",
            "command_id": "open_chrome",
            "success": exec_res.success,
            "message": exec_res.message,
            "data": exec_res.data,
            "execution_time_ms": exec_res.execution_time_ms,
        }
        report_res = await client.post("/api/v1/agent/result", json=report_payload, headers=headers)
        assert report_res.status_code == 200

        # Step 5: Verify status in database
        status_res = await client.get(
            f"/api/v1/commands/{execution_id}",
            auth=(TEST_DASHBOARD_USERNAME, TEST_DASHBOARD_PASSWORD),
        )
        assert status_res.status_code == 200
        cmd_record = status_res.json()
        assert cmd_record["status"] == "succeeded"
        assert "Opening Google Chrome" in cmd_record["result_message"]


@pytest.mark.asyncio
async def test_rapid_command_succession_no_cooldown(mock_executor):
    """
    Verifies that multiple authorized commands execute rapidly in quick succession
    (e.g. Open Chrome, Open VS Code, Open Website, Lock PC)
    with NO 60-second or 1-minute artificial restrictions.
    """
    transport = ASGITransport(app=app)
    headers = {
        "Authorization": f"Bearer {TEST_AGENT_TOKEN}",
        "X-Agent-ID": "windows-laptop-primary",
    }

    commands_to_test = [
        {"command_id": "open_chrome", "params": {}},
        {"command_id": "open_vscode", "params": {}},
        {"command_id": "open_website", "params": {"website_name": "google"}},
        {"command_id": "lock_pc", "params": {}},
    ]

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        start_time = time.perf_counter()

        # Enqueue all 4 commands in milliseconds
        execution_ids = []
        for item in commands_to_test:
            res = await client.post(
                "/api/v1/commands/enqueue",
                json={
                    "command_id": item["command_id"],
                    "parameters": item["params"],
                    "agent_id": "windows-laptop-primary",
                },
                headers=headers,
            )
            assert res.status_code == 200
            execution_ids.append(res.json()["execution_id"])

        assert len(execution_ids) == 4

        # Poll all 4 commands
        poll_res = await client.get("/api/v1/agent/poll?agent_id=windows-laptop-primary", headers=headers)
        assert poll_res.status_code == 200
        polled = poll_res.json().get("commands", [])
        assert len(polled) == 4

        # Execute and report all 4
        for cmd in polled:
            res = mock_executor.dispatch(cmd["command_id"], cmd["parameters"])
            assert res.success
            rep = await client.post(
                "/api/v1/agent/result",
                json={
                    "execution_id": cmd["execution_id"],
                    "agent_id": "windows-laptop-primary",
                    "command_id": cmd["command_id"],
                    "success": True,
                    "message": res.message,
                },
                headers=headers,
            )
            assert rep.status_code == 200

        total_elapsed = time.perf_counter() - start_time
        # All 4 operations executed in well under 5 seconds! (Proof of no 60-second limit)
        assert total_elapsed < 5.0, f"Execution took {total_elapsed}s, expected < 5.0s"


@pytest.mark.asyncio
async def test_history_and_diagnostics_require_dashboard_auth():
    transport = ASGITransport(app=app)
    agent_headers = {
        "Authorization": f"Bearer {TEST_AGENT_TOKEN}",
        "X-Agent-ID": "windows-laptop-primary",
    }

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for path in ["/api/v1/commands", "/api/v1/agents", "/dashboard"]:
            unauthenticated = await client.get(path)
            assert unauthenticated.status_code == 401

        queued = await client.post(
            "/api/v1/commands/enqueue",
            json={
                "command_id": "open_chrome",
                "parameters": {},
                "agent_id": "windows-laptop-primary",
            },
            headers=agent_headers,
        )
        assert queued.status_code == 200
        execution_id = queued.json()["execution_id"]

        unauthorized_status = await client.get(
            f"/api/v1/commands/{execution_id}"
        )
        assert unauthorized_status.status_code == 401

        dashboard_auth = (TEST_DASHBOARD_USERNAME, TEST_DASHBOARD_PASSWORD)
        history = await client.get("/api/v1/commands", auth=dashboard_auth)
        status_response = await client.get(
            f"/api/v1/commands/{execution_id}", auth=dashboard_auth
        )
        agents = await client.get("/api/v1/agents", auth=dashboard_auth)
        dashboard = await client.get("/dashboard", auth=dashboard_auth)

        assert history.status_code == 200
        assert status_response.status_code == 200
        assert status_response.json()["execution_id"] == execution_id
        assert agents.status_code == 200
        assert dashboard.status_code == 200


@pytest.mark.asyncio
async def test_api_does_not_allow_cross_origin_browser_access():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/health",
            headers={"Origin": "https://untrusted.example"},
        )

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
