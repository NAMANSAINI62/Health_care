import json
import logging
from functools import lru_cache
from typing import Dict, Any
from agents.state import ComplaintAgentState
from agents.llm import create_structured_chain
from agents.prompts import EDIT_COMPLAINT_SYSTEM
from agents.schemas import ALLOWED_COMPLAINT_FIELDS, EditComplaintOutput, normalize_output

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _get_edit_complaint_chain():
    return create_structured_chain(
        system_prompt_str=EDIT_COMPLAINT_SYSTEM.template,
        user_prompt_str="Existing Complaint Fields:\n{existing}\n\nUser Edit Request:\n'{user_msg}'",
        output_schema=EditComplaintOutput,
    )


async def edit_complaint_tool_node(state: ComplaintAgentState) -> ComplaintAgentState:
    """Node 2B: Extracts partial updates, validates keys against the 12 QMS fields, diffs against DB, and preserves untouched fields."""
    user_msg = state.get("user_message", "")
    existing = state.get("existing_fields", {}) or {}
    state["tool_used"] = "edit_complaint"

    try:
        raw_res = await _get_edit_complaint_chain().ainvoke(
            {"existing": json.dumps(existing, indent=2), "user_msg": user_msg}
        )
        res = normalize_output(raw_res)
        updates: Dict[str, Any] = res.get("updated_fields", {}) or {}

        merged = existing.copy()
        changed: Dict[str, Dict[str, Any]] = {}
        allowed_set = set(ALLOWED_COMPLAINT_FIELDS)

        for field, new_val in updates.items():
            if field not in allowed_set:
                continue
            old_val = merged.get(field, "")
            new_val_str = str(new_val if new_val is not None else "")
            if old_val != new_val_str:
                changed[field] = {"old_value": old_val, "new_value": new_val_str}
                merged[field] = new_val_str

        state["extracted_fields"] = {k: v for k, v in updates.items() if k in allowed_set}
        state["merged_fields"] = merged
        state["changed_fields"] = changed
    except Exception as e:
        logger.error(f"edit_complaint_tool LLM failed, preserving existing fields untouched: {e}")
        state["extracted_fields"] = {}
        state["merged_fields"] = existing.copy()
        state["changed_fields"] = {}
        state["failed_node"] = "edit_complaint_node"
        state["error"] = (
            "Unable to process your edit right now because the AI service is temporarily unavailable. "
            "Your existing complaint fields have been kept safe and unchanged. Please try again in a moment."
        )

    return state
