"""
Alexa Skills Kit Request and Intent Handler.
Processes LaunchRequest, IntentRequest, and SessionEndedRequest.
Handles confirmation flows for high-risk actions, slot extraction,
and returns compliant Alexa response payloads.
"""

from typing import Dict, Any, Optional
from cloud.command_broker import CommandBroker
from cloud.models import CommandStatus
from cloud.logging_config import setup_logger

logger = setup_logger("alexa_handler")


def validate_alexa_response(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict) or payload.get("version") != "1.0":
        raise ValueError("Alexa response must use version 1.0")

    response = payload.get("response")
    if not isinstance(response, dict):
        raise ValueError("Alexa response object is missing")

    def validate_speech(speech: Any) -> None:
        if not isinstance(speech, dict):
            raise ValueError("Alexa outputSpeech object is missing")
        speech_type = speech.get("type")
        text_field = {"PlainText": "text", "SSML": "ssml"}.get(speech_type)
        if (
            not text_field
            or not isinstance(speech.get(text_field), str)
            or not speech[text_field].strip()
        ):
            raise ValueError("Alexa outputSpeech must contain non-empty PlainText or SSML")

    validate_speech(response.get("outputSpeech"))
    if not isinstance(response.get("shouldEndSession"), bool):
        raise ValueError("Alexa shouldEndSession must be a boolean")

    reprompt = response.get("reprompt")
    if reprompt is not None:
        if not isinstance(reprompt, dict):
            raise ValueError("Alexa reprompt must be an object")
        validate_speech(reprompt.get("outputSpeech"))

    if "sessionAttributes" in payload and not isinstance(
        payload["sessionAttributes"], dict
    ):
        raise ValueError("Alexa sessionAttributes must be an object")

    return payload


def build_alexa_response(
    speech_text: str,
    reprompt_text: Optional[str] = None,
    should_end_session: bool = True,
    card_title: str = "PC Commander",
    session_attributes: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Generates standard Amazon Alexa Skills Kit JSON response payload."""
    response: Dict[str, Any] = {
        "version": "1.0",
        "sessionAttributes": session_attributes or {},
        "response": {
            "outputSpeech": {
                "type": "PlainText",
                "text": speech_text,
            },
            "card": {
                "type": "Simple",
                "title": card_title,
                "content": speech_text,
            },
            "shouldEndSession": should_end_session,
        },
    }

    if reprompt_text and not should_end_session:
        response["response"]["reprompt"] = {
            "outputSpeech": {
                "type": "PlainText",
                "text": reprompt_text,
            }
        }

    return validate_alexa_response(response)


class AlexaSkillHandler:
    """Processes Alexa payloads and interfaces with CommandBroker."""

    def __init__(self, broker: CommandBroker) -> None:
        self.broker = broker

    async def handle_request(self, alexa_json: Dict[str, Any]) -> Dict[str, Any]:
        """Routes Alexa JSON request to the appropriate handler."""
        request_obj = alexa_json.get("request", {})
        request_type = request_obj.get("type", "")
        session = alexa_json.get("session", {})
        session_attrs = session.get("attributes", {})

        logger.info(f"Received Alexa request type: '{request_type}'")

        if request_type == "LaunchRequest":
            return self._handle_launch()

        elif request_type == "IntentRequest":
            return await self._handle_intent(request_obj, session_attrs)

        elif request_type == "SessionEndedRequest":
            return self._handle_session_ended(request_obj)

        return build_alexa_response(
            "I couldn't process that request. Please try again.",
            should_end_session=True,
        )

    def _handle_launch(self) -> Dict[str, Any]:
        """Handles invocation without intent: 'Alexa, open PC Commander'."""
        welcome = (
            "PC Commander online. Your workstation is connected and ready. "
            "I can launch applications, navigate websites, manage your computer, "
            "and check your system status. Just tell me what you need. "
            "Your command, my execution. What are we doing today?"
        )
        reprompt = "What would you like me to do on your workstation?"
        return build_alexa_response(
            speech_text=welcome,
            reprompt_text=reprompt,
            should_end_session=False,
            card_title="PC Commander - Ready",
        )

    async def _handle_intent(
        self, request_obj: Dict[str, Any], session_attrs: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Handles specific user intents."""
        intent = request_obj.get("intent", {})
        intent_name = intent.get("name", "")
        slots = intent.get("slots", {})
        dialog_state = request_obj.get("dialogState")
        intent_confirmation = intent.get("confirmationStatus")

        logger.info(f"Processing Intent: '{intent_name}' (confirmation: {intent_confirmation})")

        # Built-in Amazon Intents
        if intent_name in ["AMAZON.CancelIntent", "AMAZON.StopIntent"]:
            return build_alexa_response("Goodbye.", should_end_session=True)

        if intent_name == "AMAZON.HelpIntent":
            help_text = (
                "I can open Chrome or VS Code, navigate to a website, lock or "
                "sleep your workstation, and check its status. What would you like?"
            )
            return build_alexa_response(
                help_text,
                reprompt_text="What should I take care of?",
                should_end_session=False,
            )

        if intent_name == "AMAZON.FallbackIntent":
            return build_alexa_response(
                "I didn't recognise that command. Tell me what you'd like me to do.",
                reprompt_text="What would you like me to do?",
                should_end_session=False,
            )

        # Confirm / Cancel Action for High-Risk Commands
        if intent_name in ["ConfirmActionIntent", "AMAZON.YesIntent"]:
            pending = session_attrs.get("pending_action")
            if pending in ["shutdown_pc", "restart_pc"]:
                return await self._dispatch_and_respond(pending, {})
            else:
                return build_alexa_response(
                    "There is no action waiting for confirmation.",
                    should_end_session=True,
                )

        if intent_name in ["CancelActionIntent", "AMAZON.NoIntent"]:
            pending = session_attrs.get("pending_action")
            if pending:
                return build_alexa_response("Action cancelled.", should_end_session=True)
            return build_alexa_response("Okay.", should_end_session=True)

        # High-Risk Commands Requiring Confirmation
        if intent_name == "ShutdownPCIntent":
            if intent_confirmation == "CONFIRMED":
                return await self._dispatch_and_respond("shutdown_pc", {})
            elif intent_confirmation == "DENIED":
                return build_alexa_response("Shutdown cancelled.", should_end_session=True)
            else:
                # Prompt confirmation
                prompt = "Are you sure you want to shut down your computer? Say yes to confirm or no to cancel."
                return build_alexa_response(
                    prompt,
                    reprompt_text="Say yes to shut down, or no to cancel.",
                    should_end_session=False,
                    session_attributes={"pending_action": "shutdown_pc"},
                )

        if intent_name == "RestartPCIntent":
            if intent_confirmation == "CONFIRMED":
                return await self._dispatch_and_respond("restart_pc", {})
            elif intent_confirmation == "DENIED":
                return build_alexa_response("Restart cancelled.", should_end_session=True)
            else:
                prompt = "Are you sure you want to restart your computer? Say yes to confirm or no to cancel."
                return build_alexa_response(
                    prompt,
                    reprompt_text="Say yes to restart, or no to cancel.",
                    should_end_session=False,
                    session_attributes={"pending_action": "restart_pc"},
                )

        # Direct Predefined Commands
        if intent_name == "OpenChromeIntent":
            return await self._dispatch_and_respond("open_chrome", {})

        if intent_name == "OpenVSCodeIntent":
            return await self._dispatch_and_respond("open_vscode", {})

        if intent_name == "OpenWebsiteIntent":
            website_slot = slots.get("WebsiteName") or slots.get("website_name") or {}
            site_value = website_slot.get("value")
            # If resolution values are present, prefer resolved value
            resolutions = (
                website_slot.get("resolutions", {})
                .get("resolutionsPerAuthority", [{}])[0]
                .get("values", [{}])[0]
                .get("value", {})
                .get("name")
            )
            chosen_site = resolutions or site_value

            if not chosen_site:
                return build_alexa_response(
                    "Which website would you like to open? For example, YouTube, Google, or GitHub.",
                    reprompt_text="Which website should I open?",
                    should_end_session=False,
                )

            return await self._dispatch_and_respond(
                "open_website", {"website_name": chosen_site}
            )

        if intent_name == "LockPCIntent":
            return await self._dispatch_and_respond("lock_pc", {})

        if intent_name == "SleepPCIntent":
            return await self._dispatch_and_respond("sleep_pc", {})

        if intent_name == "CancelShutdownIntent":
            return await self._dispatch_and_respond("cancel_shutdown", {})

        if intent_name == "PCStatusIntent":
            return await self._dispatch_and_respond("pc_status", {})

        if intent_name == "CommandStatusIntent":
            return await self._dispatch_and_respond("command_status", {})

        if intent_name == "RunCustomCommandIntent":
            cmd_slot = slots.get("CommandName") or slots.get("command_name") or {}
            cmd_name = cmd_slot.get("value")
            if not cmd_name:
                return build_alexa_response(
                    "Which custom command would you like me to run?",
                    reprompt_text="Which command should I run on your computer?",
                    should_end_session=False,
                )
            return await self._dispatch_and_respond(
                "run_custom", {"command_name": cmd_name}
            )

        return build_alexa_response(
            "I didn't recognise that command. Tell me what you'd like me to do.",
            should_end_session=True,
        )

    async def _dispatch_and_respond(
        self,
        command_id: str,
        params: Dict[str, Any],
        agent_id: str = "windows-laptop-primary",
    ) -> Dict[str, Any]:
        """Dispatches command to broker and translates outcome to natural Alexa speech."""
        # Check if agent is currently reachable
        if not self.broker.is_agent_online(agent_id):
            return build_alexa_response(
                "I can't reach your workstation right now. Please check whether "
                "your Windows Agent is running.",
                should_end_session=True,
            )

        # Dispatch command with synchronous wait window (up to 5.0s)
        record = await self.broker.dispatch_command(
            command_id=command_id,
            parameters=params,
            agent_id=agent_id,
            wait_for_result=True,
            wait_timeout=5.0,
        )

        if record.status == CommandStatus.SUCCEEDED:
            success_responses = {
                "open_chrome": "Chrome is up. Your browsing station is ready.",
                "open_vscode": "VS Code launched. Time to build something.",
                "open_website": "Done. Taking you there now.",
                "lock_pc": "Workstation secured. See you soon.",
                "sleep_pc": "Putting your workstation to sleep. Goodnight.",
                "cancel_shutdown": "Shutdown cancelled. Your workstation stays online.",
                "restart_pc": "Restart command initiated. See you after reboot.",
                "shutdown_pc": "Shutdown initiated. Your workstation is signing off.",
            }
            if command_id == "pc_status":
                details = record.result_message or "Your system status is unavailable."
                msg = f"Running a quick system check. Here's what I found. {details}"
            elif (
                command_id == "cancel_shutdown"
                and record.result_message == "There is no scheduled shutdown to cancel."
            ):
                msg = "There's no scheduled shutdown to cancel. Your workstation stays online."
            else:
                msg = success_responses.get(
                    command_id,
                    record.result_message or "Done. Your command is complete.",
                )
            return build_alexa_response(msg, should_end_session=True)

        elif record.status in [
            CommandStatus.FAILED,
            CommandStatus.EXPIRED,
            CommandStatus.CANCELLED,
        ]:
            return build_alexa_response(
                "I couldn't complete that operation. Let's try again.",
                should_end_session=True,
            )

        elif record.status in [CommandStatus.DISPATCHED, CommandStatus.RUNNING]:
            return build_alexa_response(
                "Your command has been sent to the workstation and is processing.",
                should_end_session=True,
            )

        else:
            return build_alexa_response(
                "Your command is queued for the workstation.",
                should_end_session=True,
            )

    def _handle_session_ended(self, request_obj: Dict[str, Any]) -> Dict[str, Any]:
        """Handles SessionEndedRequest."""
        reason = request_obj.get("reason", "USER_INITIATED")
        logger.info(f"Alexa session ended. Reason: {reason}")
        return build_alexa_response("Goodbye.", should_end_session=True)
