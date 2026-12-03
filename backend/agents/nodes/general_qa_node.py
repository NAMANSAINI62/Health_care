import json
import logging
from functools import lru_cache
from agents.state import ComplaintAgentState
from agents.llm import create_text_chain
from agents.prompts import GENERAL_QA_SYSTEM

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _get_general_qa_chain():
    return create_text_chain(
        system_prompt_str=GENERAL_QA_SYSTEM.template,
        user_prompt_str=(
            "Current Complaint Context (empty if none active):\n{existing}\n\n"
            "User Message:\n{user_msg}"
        ),
    )


async def general_qa_node(state: ComplaintAgentState) -> ComplaintAgentState:
    """Node 2D: Handles greetings and general/contextual Q&A without mutating complaint fields or creating blank records."""
    user_msg = state.get("user_message", "")
    existing = state.get("existing_fields", {}) or {}
    has_existing = any(bool(v) for v in existing.values())

    context_str = json.dumps(existing, indent=2) if has_existing else "No active complaint loaded."

    try:
        answer = await _get_general_qa_chain().ainvoke(
            {"existing": context_str, "user_msg": user_msg}
        )
        msg = str(answer).strip() or "Hello! How can I assist you with a pharmaceutical complaint today?"
    except Exception as e:
        logger.warning(f"general_qa_node LLM failed, using static fallback: {e}")
        state["failed_node"] = "general_qa_node"
        msg = (
            "Hello! The AI assistant is temporarily busy right now. "
            "You can try again in a moment, or describe a complaint / upload a document directly."
        )

    state["merged_fields"] = existing.copy()
    state["changed_fields"] = {}
    state["tool_used"] = "general_qa"
    state["assistant_message"] = msg
    return state
