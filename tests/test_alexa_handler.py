"""
Unit tests for the Alexa Skill request and intent handler.
"""

import json
import pytest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from cloud.alexa_handler import AlexaSkillHandler
from cloud.models import CommandStatus


@pytest.fixture
def sample_utterances():
    path = Path(__file__).resolve().parent.parent / "alexa_skill" / "test_utterances.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@pytest.mark.asyncio
async def test_alexa_launch_request(alexa_handler, sample_utterances):
    """LaunchRequest returns welcome text and keeps session active."""
    payload = sample_utterances["launch_request"]
    res = await alexa_handler.handle_request(payload)

    assert not res["response"]["shouldEndSession"]
    speech = res["response"]["outputSpeech"]["text"]
    assert speech == (
        "PC Commander online. Your workstation is connected and ready. "
        "I can launch applications, navigate websites, manage your computer, "
        "and check your system status. Just tell me what you need. "
        "Your command, my execution. What are we doing today?"
    )
    assert "reprompt" in res["response"]


@pytest.mark.asyncio
async def test_session_ended_request_returns_complete_response(alexa_handler):
    response = await alexa_handler.handle_request(
        {
            "request": {
                "type": "SessionEndedRequest",
                "reason": "USER_INITIATED",
            },
            "session": {},
        }
    )

    assert response["version"] == "1.0"
    assert response["response"]["outputSpeech"] == {
        "type": "PlainText",
        "text": "Goodbye.",
    }
    assert response["response"]["shouldEndSession"] is True


def test_interaction_model_uses_pc_commander_invocation():
    model_path = (
        Path(__file__).resolve().parent.parent
        / "alexa_skill"
        / "interaction_model"
        / "en-US.json"
    )
    with open(model_path, "r", encoding="utf-8") as model_file:
        model = json.load(model_file)
    assert model["interactionModel"]["languageModel"]["invocationName"] == "pc commander"


@pytest.mark.asyncio
async def test_alexa_agent_offline_honest_response(alexa_handler, sample_utterances):
    """When the PC agent is offline, Alexa states the computer is offline."""
    payload = sample_utterances["open_chrome_intent"]
    # Agent has not connected or sent heartbeat
    res = await alexa_handler.handle_request(payload)

    speech = res["response"]["outputSpeech"]["text"]
    assert speech == (
        "I can't reach your workstation right now. Please check whether "
        "your Windows Agent is running."
    )
    assert res["response"]["shouldEndSession"]


@pytest.mark.asyncio
async def test_alexa_open_chrome_online(alexa_handler, sample_utterances):
    """When agent is online, command is dispatched and real outcome returned."""
    # Simulate online agent
    alexa_handler.broker.record_heartbeat("windows-laptop-primary", {"os": "Windows 11"})

    payload = sample_utterances["open_chrome_intent"]
    res = await alexa_handler.handle_request(payload)

    speech = res["response"]["outputSpeech"]["text"]
    # Since agent is polling (no real websocket connected in this unit test), it reports queued/dispatched
    assert "queued" in speech or "dispatched" in speech or "Chrome" in speech


@pytest.mark.asyncio
async def test_alexa_shutdown_confirmation_flow(alexa_handler, sample_utterances):
    """Shutdown request asks for explicit confirmation before executing."""
    alexa_handler.broker.record_heartbeat("windows-laptop-primary", {"os": "Windows 11"})

    # Step 1: Unconfirmed shutdown request
    req1 = sample_utterances["shutdown_pc_intent_unconfirmed"]
    res1 = await alexa_handler.handle_request(req1)

    assert not res1["response"]["shouldEndSession"]
    speech1 = res1["response"]["outputSpeech"]["text"]
    assert "Are you sure you want to shut down" in speech1
    assert res1["sessionAttributes"].get("pending_action") == "shutdown_pc"

    # Step 2: User says yes / confirm
    req2 = sample_utterances["confirm_action_intent"]
    res2 = await alexa_handler.handle_request(req2)
    assert res2["response"]["shouldEndSession"]


@pytest.mark.asyncio
async def test_alexa_open_website(alexa_handler, sample_utterances):
    """Website intent extracts slot value and dispatches command."""
    alexa_handler.broker.record_heartbeat("windows-laptop-primary", {"os": "Windows 11"})

    payload = sample_utterances["open_website_intent"]
    res = await alexa_handler.handle_request(payload)

    speech = res["response"]["outputSpeech"]["text"]
    assert "open_website" in speech or "queued" in speech or "dispatched" in speech


@pytest.mark.asyncio
async def test_open_website_intent_reads_model_slot_and_resolution(
    alexa_handler, monkeypatch
):
    monkeypatch.setattr(alexa_handler.broker, "is_agent_online", lambda _: True)
    dispatch = AsyncMock(
        return_value=SimpleNamespace(
            status=CommandStatus.SUCCEEDED,
            result_message="Confirmed by agent.",
        )
    )
    monkeypatch.setattr(alexa_handler.broker, "dispatch_command", dispatch)

    response = await alexa_handler.handle_request(
        {
            "session": {"attributes": {}},
            "request": {
                "type": "IntentRequest",
                "intent": {
                    "name": "OpenWebsiteIntent",
                    "slots": {
                        "WebsiteName": {
                            "name": "WebsiteName",
                            "value": "youtube.com",
                            "resolutions": {
                                "resolutionsPerAuthority": [
                                    {
                                        "values": [
                                            {"value": {"name": "youtube"}}
                                        ]
                                    }
                                ]
                            },
                        }
                    },
                },
            },
        }
    )

    dispatch.assert_awaited_once_with(
        command_id="open_website",
        parameters={"website_name": "youtube"},
        agent_id="windows-laptop-primary",
        wait_for_result=True,
        wait_timeout=5.0,
    )
    assert response["response"]["outputSpeech"]["text"] == (
        "Done. Taking you there now."
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "slots",
    [
        {},
        {"website": {"name": "website", "value": "youtube.com"}},
    ],
)
async def test_open_website_intent_prompts_when_model_slot_is_missing(
    alexa_handler, monkeypatch, slots
):
    dispatch = AsyncMock()
    monkeypatch.setattr(alexa_handler.broker, "dispatch_command", dispatch)

    response = await alexa_handler.handle_request(
        {
            "session": {"attributes": {}},
            "request": {
                "type": "IntentRequest",
                "intent": {
                    "name": "OpenWebsiteIntent",
                    "slots": slots,
                },
            },
        }
    )

    assert response["response"]["outputSpeech"]["text"].startswith(
        "Which website would you like to open?"
    )
    assert response["response"]["shouldEndSession"] is False
    dispatch.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("intent_name", "slots", "command_id", "params"),
    [
        ("OpenChromeIntent", {}, "open_chrome", {}),
        ("OpenVSCodeIntent", {}, "open_vscode", {}),
        (
            "OpenWebsiteIntent",
            {"WebsiteName": {"value": "youtube"}},
            "open_website",
            {"website_name": "youtube"},
        ),
        ("LockPCIntent", {}, "lock_pc", {}),
        ("SleepPCIntent", {}, "sleep_pc", {}),
        ("CancelShutdownIntent", {}, "cancel_shutdown", {}),
        ("PCStatusIntent", {}, "pc_status", {}),
        ("CommandStatusIntent", {}, "command_status", {}),
        (
            "RunCustomCommandIntent",
            {"CommandName": {"value": "notepad"}},
            "run_custom",
            {"command_name": "notepad"},
        ),
    ],
)
async def test_existing_intents_keep_command_mappings(
    alexa_handler, monkeypatch, intent_name, slots, command_id, params
):
    """Voice response changes do not alter any existing safe-command mapping."""
    monkeypatch.setattr(alexa_handler.broker, "is_agent_online", lambda _: True)
    dispatch = AsyncMock(
        return_value=SimpleNamespace(
            status=CommandStatus.SUCCEEDED,
            result_message="Confirmed by agent.",
        )
    )
    monkeypatch.setattr(alexa_handler.broker, "dispatch_command", dispatch)

    response = await alexa_handler._handle_intent(
        {"intent": {"name": intent_name, "slots": slots}}, {}
    )

    dispatch.assert_awaited_once_with(
        command_id=command_id,
        parameters=params,
        agent_id="windows-laptop-primary",
        wait_for_result=True,
        wait_timeout=5.0,
    )
    assert response["response"]["shouldEndSession"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("intent_name", "command_id", "confirmation"),
    [
        ("ShutdownPCIntent", "shutdown_pc", "shutdown_pc"),
        ("RestartPCIntent", "restart_pc", "restart_pc"),
    ],
)
async def test_shutdown_and_restart_still_require_confirmation(
    alexa_handler, monkeypatch, intent_name, command_id, confirmation
):
    monkeypatch.setattr(alexa_handler.broker, "is_agent_online", lambda _: True)
    dispatch = AsyncMock(
        return_value=SimpleNamespace(
            status=CommandStatus.SUCCEEDED,
            result_message="Confirmed by agent.",
        )
    )
    monkeypatch.setattr(alexa_handler.broker, "dispatch_command", dispatch)
    pending = await alexa_handler._handle_intent(
        {
            "intent": {
                "name": intent_name,
                "slots": {},
                "confirmationStatus": "NONE",
            }
        },
        {},
    )
    assert not pending["response"]["shouldEndSession"]
    assert pending["sessionAttributes"]["pending_action"] == confirmation
    dispatch.assert_not_awaited()

    await alexa_handler._handle_intent(
        {"intent": {"name": "ConfirmActionIntent", "slots": {}}},
        {"pending_action": confirmation},
    )
    dispatch.assert_awaited_once()
    assert dispatch.await_args.kwargs["command_id"] == command_id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("command_id", "status", "expected"),
    [
        (
            "open_chrome",
            CommandStatus.SUCCEEDED,
            "Chrome is up. Your browsing station is ready.",
        ),
        (
            "open_vscode",
            CommandStatus.SUCCEEDED,
            "VS Code launched. Time to build something.",
        ),
        ("open_website", CommandStatus.SUCCEEDED, "Done. Taking you there now."),
        ("lock_pc", CommandStatus.SUCCEEDED, "Workstation secured. See you soon."),
        (
            "sleep_pc",
            CommandStatus.SUCCEEDED,
            "Putting your workstation to sleep. Goodnight.",
        ),
        (
            "cancel_shutdown",
            CommandStatus.SUCCEEDED,
            "Shutdown cancelled. Your workstation stays online.",
        ),
        (
            "restart_pc",
            CommandStatus.SUCCEEDED,
            "Restart command initiated. See you after reboot.",
        ),
        (
            "shutdown_pc",
            CommandStatus.SUCCEEDED,
            "Shutdown initiated. Your workstation is signing off.",
        ),
        (
            "pc_status",
            CommandStatus.SUCCEEDED,
            "Running a quick system check. Here's what I found. Agent status.",
        ),
        (
            "open_chrome",
            CommandStatus.FAILED,
            "I couldn't complete that operation. Let's try again.",
        ),
        (
            "open_chrome",
            CommandStatus.DISPATCHED,
            "Your command has been sent to the workstation and is processing.",
        ),
        (
            "open_chrome",
            CommandStatus.QUEUED,
            "Your command is queued for the workstation.",
        ),
        (
            "open_chrome",
            CommandStatus.EXPIRED,
            "I couldn't complete that operation. Let's try again.",
        ),
    ],
)
async def test_dispatch_speech_reflects_confirmed_command_status(
    alexa_handler, monkeypatch, command_id, status, expected
):
    monkeypatch.setattr(alexa_handler.broker, "is_agent_online", lambda _: True)
    monkeypatch.setattr(
        alexa_handler.broker,
        "dispatch_command",
        AsyncMock(
            return_value=SimpleNamespace(
                status=status,
                result_message="Agent status.",
            )
        ),
    )

    response = await alexa_handler._dispatch_and_respond(command_id, {})
    assert response["response"]["outputSpeech"]["text"] == expected


@pytest.mark.asyncio
async def test_cancel_shutdown_reports_when_nothing_was_scheduled(
    alexa_handler, monkeypatch
):
    monkeypatch.setattr(alexa_handler.broker, "is_agent_online", lambda _: True)
    monkeypatch.setattr(
        alexa_handler.broker,
        "dispatch_command",
        AsyncMock(
            return_value=SimpleNamespace(
                status=CommandStatus.SUCCEEDED,
                result_message="There is no scheduled shutdown to cancel.",
            )
        ),
    )

    response = await alexa_handler._dispatch_and_respond("cancel_shutdown", {})
    assert response["response"]["outputSpeech"]["text"] == (
        "There's no scheduled shutdown to cancel. Your workstation stays online."
    )


@pytest.mark.asyncio
async def test_alexa_fallback_and_unknown_intent_are_helpful(alexa_handler):
    expected = "I didn't recognise that command. Tell me what you'd like me to do."
    fallback = await alexa_handler._handle_intent(
        {"intent": {"name": "AMAZON.FallbackIntent", "slots": {}}}, {}
    )
    unknown = await alexa_handler._handle_intent(
        {"intent": {"name": "UnexpectedIntent", "slots": {}}}, {}
    )
    assert fallback["response"]["outputSpeech"]["text"] == expected
    assert unknown["response"]["outputSpeech"]["text"] == expected
