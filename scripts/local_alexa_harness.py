"""Run Alexa request JSON through the production intent handler without a server."""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cloud.alexa_handler import AlexaSkillHandler, validate_alexa_response
from cloud.models import CommandStatus


class LocalTestBroker:
    """Offline broker double; simulation never sends commands to a workstation."""

    def __init__(self, simulate_agent: bool) -> None:
        self.simulate_agent = simulate_agent

    def is_agent_online(self, agent_id: str) -> bool:
        return self.simulate_agent

    async def dispatch_command(
        self,
        command_id: str,
        parameters: Dict[str, Any],
        agent_id: str,
        wait_for_result: bool,
        wait_timeout: float,
    ) -> SimpleNamespace:
        return SimpleNamespace(
            status=CommandStatus.SUCCEEDED,
            result_message=(
                f"Local simulation only; no workstation command was sent ({command_id})."
            ),
        )


async def run_payload(
    payload: Dict[str, Any], simulate_agent: bool = False
) -> Dict[str, Any]:
    """Run one decoded Alexa payload through the shared production handler."""
    handler = AlexaSkillHandler(LocalTestBroker(simulate_agent))
    return validate_alexa_response(await handler.handle_request(payload))


def _read_payload(path: Optional[Path]) -> Dict[str, Any]:
    raw_json = path.read_text(encoding="utf-8") if path else sys.stdin.read()
    payload = json.loads(raw_json)
    if not isinstance(payload, dict):
        raise ValueError("Alexa request JSON must be an object.")
    return payload


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run Alexa JSON locally through AlexaSkillHandler. "
            "This command does not start a web server or connect to a Windows Agent."
        )
    )
    parser.add_argument(
        "json_file",
        nargs="?",
        type=Path,
        help="Path to an Alexa request JSON file; reads standard input if omitted.",
    )
    parser.add_argument(
        "--simulate-agent",
        action="store_true",
        help="Simulate successful dispatch responses without sending any commands.",
    )
    args = parser.parse_args(argv)

    try:
        payload = _read_payload(args.json_file)
        response = asyncio.run(run_payload(payload, simulate_agent=args.simulate_agent))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"Could not process Alexa test input: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(response, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
