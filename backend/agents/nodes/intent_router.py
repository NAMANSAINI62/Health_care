import logging
from functools import lru_cache
from agents.state import ComplaintAgentState
from agents.llm import create_structured_chain
from agents.prompts import INTENT_ROUTER_SYSTEM, INTENT_ROUTER_USER
from agents.schemas import IntentOutput, normalize_output

logger = logging.getLogger(__name__)

EXACT_GREETINGS = {"hi", "hello", "hey", "thanks", "thank you", "help"}


@lru_cache(maxsize=1)
def _get_intent_router_chain():
    return create_structured_chain(
        system_prompt_str=INTENT_ROUTER_SYSTEM.template,
        user_prompt_str=INTENT_ROUTER_USER.template,
        output_schema=IntentOutput,
    )


def _emergency_intent_fallback(user_msg: str, complaint_id) -> str:
    """Used ONLY if both Groq and Gemini fail completely."""
    lowered = user_msg.strip().lower()
    if lowered in EXACT_GREETINGS:
        return "general_qa"
    if complaint_id and lowered.endswith("?"):
        return "general_qa"
    return "log_complaint"


async def intent_router_node(state: ComplaintAgentState) -> ComplaintAgentState:
    """Node 1: Semantically classifies user input into log_complaint, edit_complaint, document_extraction, or general_qa."""
    user_msg = state.get("user_message", "")
    doc_text = state.get("document_text", "")
    complaint_id = state.get("complaint_id")

    if doc_text and doc_text.strip():
        state["intent"] = "document_extraction"
        return state

    if user_msg.strip().lower() in EXACT_GREETINGS:
        state["intent"] = "general_qa"
        return state

    try:
        raw_result = await _get_intent_router_chain().ainvoke(
            {"complaint_id": complaint_id, "user_msg": user_msg}
        )
        result = normalize_output(raw_result)
        intent = result.get("intent", "log_complaint")

        if intent not in ("log_complaint", "edit_complaint", "document_extraction", "general_qa"):
            intent = "log_complaint"
    except Exception as e:
        logger.warning(f"intent_router LLM failed, using emergency fallback: {e}")
        intent = _emergency_intent_fallback(user_msg, complaint_id)

    state["intent"] = intent
    return state
