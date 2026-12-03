import logging
from functools import lru_cache
from agents.state import ComplaintAgentState
from agents.llm import create_structured_chain
from agents.prompts import LOG_COMPLAINT_SYSTEM
from agents.schemas import ALLOWED_COMPLAINT_FIELDS, ComplaintFieldsOutput, normalize_output

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _get_log_complaint_chain():
    return create_structured_chain(
        system_prompt_str=LOG_COMPLAINT_SYSTEM.template,
        user_prompt_str="Customer Complaint Message: {user_msg}",
        output_schema=ComplaintFieldsOutput,
    )


async def log_complaint_tool_node(state: ComplaintAgentState) -> ComplaintAgentState:
    """Node 2A: Extracts ALL 12 complaint fields explicitly mentioned in user complaint text."""
    user_msg = state.get("user_message", "")
    state["tool_used"] = "log_complaint"

    try:
        raw_extracted = await _get_log_complaint_chain().ainvoke({"user_msg": user_msg})
        extracted = normalize_output(raw_extracted)
        cleaned = {k: str(extracted.get(k, "") or "") for k in ALLOWED_COMPLAINT_FIELDS}
    except Exception as e:
        logger.error(f"log_complaint_tool LLM failed, saving raw description fallback: {e}")
        cleaned = {k: "" for k in ALLOWED_COMPLAINT_FIELDS}
        cleaned["complaint_description"] = user_msg.strip()
        state["status"] = "In Progress"
        state["failed_node"] = "log_complaint_node"
        state["error"] = (
            "AI field extraction is temporarily unavailable, so I saved your raw complaint text "
            "under Complaint Description. Please review or complete the remaining fields manually."
        )

    state["extracted_fields"] = cleaned
    state["merged_fields"] = cleaned.copy()
    state["changed_fields"] = {
        k: {"old_value": "", "new_value": v} for k, v in cleaned.items() if v
    }

    return state
