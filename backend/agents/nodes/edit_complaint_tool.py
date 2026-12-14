import json
import logging
from functools import lru_cache
from typing import Dict, Any, Literal
from langgraph.types import Command
from agents.state import ComplaintAgentState
from agents.llm import create_structured_chain
from agents.prompts import EDIT_COMPLAINT_SYSTEM, EDIT_COMPLAINT_USER
from agents.schemas import ALLOWED_COMPLAINT_FIELDS, EditComplaintOutput, normalize_output

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _get_edit_complaint_chain():
    return create_structured_chain(
        system_prompt_str=EDIT_COMPLAINT_SYSTEM.template,
        user_prompt_str=EDIT_COMPLAINT_USER.template,
        output_schema=EditComplaintOutput,
    )


async def edit_complaint_tool_node(
    state: ComplaintAgentState,
) -> Command[Literal["risk_assessment_node", "response_formatter_node"]]:
    """Node 2B: Extracts partial updates, computes Part 11 diffs, and routes via Command (skips risk on error)."""
    user_msg = state.get("user_message", "")
    existing = state.get("existing_fields", {}) or {}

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

        return Command(
            goto="risk_assessment_node",
            update={
                "tool_used": "edit_complaint",
                "extracted_fields": {k: v for k, v in updates.items() if k in allowed_set},
                "merged_fields": merged,
                "changed_fields": changed,
            },
        )
    except Exception as e:
        logger.error(f"edit_complaint_tool LLM failed, preserving existing fields untouched: {e}")
        return Command(
            goto="response_formatter_node",
            update={
                "tool_used": "edit_complaint",
                "extracted_fields": {},
                "merged_fields": existing.copy(),
                "changed_fields": {},
                "failed_node": "edit_complaint_node",
                "error": (
                    "Unable to process your edit right now because the AI service is temporarily unavailable. "
                    "Your existing complaint fields have been kept safe and unchanged. Please try again in a moment."
                ),
            },
        )
