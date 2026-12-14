import logging
from functools import lru_cache
from agents.state import ComplaintAgentState
from agents.llm import create_structured_chain
from agents.prompts import INTENT_ROUTER_SYSTEM
from agents.schemas import IntentOutput, normalize_output

logger = logging.getLogger(__name__)

GREETING_KEYWORDS = ("hi", "hello", "hey", "good morning", "good afternoon", "good evening", "help", "thanks", "thank you")
UPDATE_KEYWORDS = ("update", "change", "correct", "sorry", "instead", "is actually", "should be", "wrong", "fix")


@lru_cache(maxsize=1)
def _get_intent_router_chain():
    return create_structured_chain(
        system_prompt_str=INTENT_ROUTER_SYSTEM.template,
        user_prompt_str="Existing Complaint ID: {complaint_id}\nUser Input: {user_msg}",
        output_schema=IntentOutput,
    )


def _deterministic_intent_fallback(user_msg: str, complaint_id) -> str:
    """Rule-based intent fallback used if both Groq and Gemini fail."""
    lowered = user_msg.strip().lower()
    if complaint_id:
        if lowered.endswith("?") and not any(k in lowered for k in UPDATE_KEYWORDS):
            return "general_qa"
        return "edit_complaint"
    if lowered in GREETING_KEYWORDS or (len(lowered.split()) <= 5 and any(lowered.startswith(g) for g in GREETING_KEYWORDS)):
        return "general_qa"
    return "log_complaint"


async def intent_router_node(state: ComplaintAgentState) -> ComplaintAgentState:
    """Node 1: Classifies the user message into log_complaint, edit_complaint, document_extraction, or general_qa."""
    user_msg = state.get("user_message", "")
    doc_text = state.get("document_text", "")
    complaint_id = state.get("complaint_id")

    if doc_text and doc_text.strip():
        state["intent"] = "document_extraction"
        return state

    # Fast deterministic routing for obvious cases (saves 1 LLM call)
    lowered = user_msg.strip().lower()
    words = lowered.split()
    if lowered in GREETING_KEYWORDS or (len(words) <= 4 and any(lowered.startswith(g) for g in GREETING_KEYWORDS)):
        state["intent"] = "general_qa"
        return state
    if not complaint_id and len(words) >= 6 and not lowered.endswith("?"):
        state["intent"] = "log_complaint"
        return state
    if complaint_id and any(k in lowered for k in UPDATE_KEYWORDS):
        state["intent"] = "edit_complaint"
        return state

    try:
        raw_result = await _get_intent_router_chain().ainvoke(
            {"complaint_id": complaint_id, "user_msg": user_msg}
        )
        result = normalize_output(raw_result)
        intent = result.get("intent", "log_complaint")

        if intent not in ("log_complaint", "edit_complaint", "document_extraction", "general_qa"):
            intent = "log_complaint"

        if complaint_id and intent == "log_complaint":
            if any(k in user_msg.lower() for k in UPDATE_KEYWORDS):
                intent = "edit_complaint"
    except Exception as e:
        logger.warning(f"intent_router LLM failed, using deterministic fallback: {e}")
        intent = _deterministic_intent_fallback(user_msg, complaint_id)

    state["intent"] = intent
    return state
