import logging
from functools import lru_cache
from typing import Literal, Dict, Any
from langgraph.types import Command
from agents.state import ComplaintAgentState
from agents.llm import create_structured_chain
from agents.prompts import LOG_COMPLAINT_SYSTEM, LOG_COMPLAINT_USER
from agents.schemas import ALLOWED_COMPLAINT_FIELDS, ComplaintWithRiskOutput, normalize_output

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _get_log_complaint_chain():
    combined_system = (
        f"{LOG_COMPLAINT_SYSTEM.template}\n\n"
        "ALSO IN THE SAME JSON RESPONSE, include the QMS Risk Assessment keys:\n"
        "- severity: ONE of ['Minor', 'Major', 'Critical'] (Critical = potential patient harm/contamination/sterility failure; Major = dosage error/packaging defect/discoloration; Minor = minor label/cosmetic)\n"
        "- suggested_next_action: Concise QMS action item\n"
        "- initial_risk_assessment: 2-3 sentence technical risk evaluation summary\n"
        "- likely_root_cause: Technical root cause hypothesis"
    )
    return create_structured_chain(
        system_prompt_str=combined_system,
        user_prompt_str=LOG_COMPLAINT_USER.template,
        output_schema=ComplaintWithRiskOutput,
    )


async def log_complaint_tool_node(
    state: ComplaintAgentState,
) -> Command[Literal["risk_assessment_node"]]:
    """Node 2A: Extracts 12 QMS fields + Risk Assessment in 1 LLM call and hands off to risk_assessment_node via Command."""
    user_msg = state.get("user_message", "")
    update: Dict[str, Any] = {"tool_used": "log_complaint"}

    try:
        raw_extracted = await _get_log_complaint_chain().ainvoke({"user_msg": user_msg})
        extracted = normalize_output(raw_extracted)
        cleaned = {k: str(extracted.get(k, "") or "") for k in ALLOWED_COMPLAINT_FIELDS}
        raw_extra = extracted.get("extra_fields")
        extra_fields = {str(k): str(v) for k, v in raw_extra.items() if v} if isinstance(raw_extra, dict) else {}
        if extra_fields:
            cleaned["extra_fields"] = extra_fields

        if not cleaned.get("product_name") and not cleaned.get("complaint_description"):
            cleaned["complaint_description"] = user_msg.strip()
        elif extracted.get("severity"):
            update["risk_assessment"] = {
                "severity": str(extracted.get("severity", "Major")),
                "suggested_next_action": str(extracted.get("suggested_next_action") or "Route to QA Investigation"),
                "initial_risk_assessment": str(extracted.get("initial_risk_assessment") or "Potential impact on finished product quality. Investigation initiated."),
                "likely_root_cause": str(extracted.get("likely_root_cause") or "Possible primary packaging seal defect or environment exposure."),
            }
    except Exception as e:
        logger.error(f"log_complaint_tool LLM failed, saving raw description fallback: {e}")
        cleaned = {k: "" for k in ALLOWED_COMPLAINT_FIELDS}
        cleaned["complaint_description"] = user_msg.strip()
        update["status"] = "In Progress"
        update["failed_node"] = "log_complaint_node"
        update["error"] = (
            "AI field extraction is temporarily unavailable, so I saved your raw complaint text "
            "under Complaint Description. Please review or complete the remaining fields manually."
        )

    update["extracted_fields"] = cleaned
    update["merged_fields"] = cleaned.copy()
    update["changed_fields"] = {
        k: {"old_value": "", "new_value": str(v)}
        for k, v in cleaned.items()
        if v and k != "extra_fields"
    }

    return Command(goto="risk_assessment_node", update=update)
