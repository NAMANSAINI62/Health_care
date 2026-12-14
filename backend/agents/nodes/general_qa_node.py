import json
import logging
from functools import lru_cache
from typing import Literal, Dict, Any
from langgraph.graph import END
from langgraph.types import Command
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


async def general_qa_node(
    state: ComplaintAgentState,
) -> Command[Literal["__end__"]]:
    """Node 2D: Handles greetings & Pharma QMS Q&A without mutating complaint fields, routing directly to END."""
    user_msg = state.get("user_message", "")
    existing = state.get("existing_fields", {}) or {}
    context_str = json.dumps(existing, indent=2) if any(bool(v) for v in existing.values()) else "No active complaint loaded."

    update: Dict[str, Any] = {
        "merged_fields": existing.copy(),
        "changed_fields": {},
        "tool_used": "general_qa",
    }

    try:
        answer = await _get_general_qa_chain().ainvoke({"existing": context_str, "user_msg": user_msg})
        update["assistant_message"] = str(answer).strip() or "Hello! How can I assist you with a pharmaceutical complaint today?"
    except Exception as e:
        logger.warning(f"general_qa_node LLM failed, using static fallback: {e}")
        update["failed_node"] = "general_qa_node"
        update["assistant_message"] = (
            "Hello! The AI assistant is temporarily busy right now. "
            "You can try again in a moment, or describe a complaint / upload a document directly."
        )

    return Command(goto=END, update=update)
