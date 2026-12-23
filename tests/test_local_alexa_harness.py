import json
from io import StringIO

import pytest

from scripts.local_alexa_harness import main, run_payload


def _intent_payload(intent_name, slots=None, session_attributes=None):
    return {
        "version": "1.0",
        "session": {"attributes": session_attributes or {}},
        "request": {
            "type": "IntentRequest",
            "intent": {"name": intent_name, "slots": slots or {}},
        },
    }


@pytest.mark.asyncio
async def test_local_harness_launch_returns_pc_commander_welcome():
    response = await run_payload(
        {
            "version": "1.0",
            "session": {"attributes": {}},
            "request": {"type": "LaunchRequest"},
        }
    )

    assert response["version"] == "1.0"
    assert response["response"]["outputSpeech"]["type"] == "PlainText"
    assert response["response"]["outputSpeech"]["text"].startswith(
        "PC Commander online. Your workstation is connected and ready."
    )
    assert response["response"]["shouldEndSession"] is False
    assert response["response"]["card"]["title"] == "PC Commander - Ready"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("intent_name", "slots", "expected_speech"),
    [
        ("OpenChromeIntent", {}, "Chrome is up."),
        (
            "OpenVSCodeIntent",
            {},
            "VS Code launched.",
        ),
        (
            "OpenWebsiteIntent",
            {"WebsiteName": {"value": "youtube"}},
            "Done. Taking you there now.",
        ),
        ("LockPCIntent", {}, "Workstation secured."),
        ("SleepPCIntent", {}, "Putting your workstation to sleep."),
        ("CancelShutdownIntent", {}, "Shutdown cancelled."),
        ("PCStatusIntent", {}, "Running a quick system check."),
        ("CommandStatusIntent", {}, "Local simulation only"),
        (
            "RunCustomCommandIntent",
            {"CommandName": {"value": "notepad"}},
            "Local simulation only",
        ),
    ],
)
async def test_local_harness_routes_existing_intents(
    intent_name, slots, expected_speech
):
    response = await run_payload(
        _intent_payload(intent_name, slots),
        simulate_agent=True,
    )

    assert response["version"] == "1.0"
    assert response["response"]["outputSpeech"]["type"] == "PlainText"
    assert expected_speech in response["response"]["outputSpeech"]["text"]
    assert isinstance(response["response"]["shouldEndSession"], bool)


def test_local_harness_cli_prints_response_json(monkeypatch, capsys):
    request_json = json.dumps(
        {
            "version": "1.0",
            "session": {"attributes": {}},
            "request": {"type": "LaunchRequest"},
        }
    )
    monkeypatch.setattr("sys.stdin", StringIO(request_json))

    exit_code = main(["--simulate-agent"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert json.loads(captured.out)["response"]["outputSpeech"]["type"] == "PlainText"


def test_local_harness_rejects_non_object_payload(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", StringIO("[]"))

    exit_code = main([])
    captured = capsys.readouterr()

    assert exit_code == 2
    assert "must be an object" in captured.err
