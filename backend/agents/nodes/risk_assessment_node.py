import json
import logging
from functools import lru_cache
from typing import Dict, Any
from agents.state import ComplaintAgentState
from agents.llm import create_structured_chain
from agents.prompts import RISK_ASSESSMENT_SYSTEM, RISK_ASSESSMENT_USER
from agents.schemas import RiskAssessmentOutput, normalize_output

logger = logging.getLogger(__name__)

VALID_SEVERITIES = {"minor": "Minor", "major": "Major", "critical": "Critical"}
CRITICAL_SAFETY_KEYWORDS = (
    "steril", "contaminat", "glass", "particulate", "adverse",
    "hospital", "death", "fatal", "patient harm", "recall", "toxic", "foreign object",
)


@lru_cache(maxsize=1)
def _get_risk_assessment_chain():
    return create_structured_chain(
        system_prompt_str=RISK_ASSESSMENT_SYSTEM.template,
        user_prompt_str=RISK_ASSESSMENT_USER.template,
        output_schema=RiskAssessmentOutput,
    )


def _deterministic_risk_fallback(fields: Dict[str, Any]) -> Dict[str, str]:
    """Safety-first deterministic fallback if both Groq and Gemini fail during risk assessment."""
    combined_text = " ".join(str(v) for v in fields.values() if v).lower()
    is_critical = any(k in combined_text for k in CRITICAL_SAFETY_KEYWORDS)
    severity = "Critical" if is_critical else "Major"
    return {
        "severity": severity,
        "suggested_next_action": (
            "Immediate QA Escalation & Batch Hold Review (AI fallback — verify manually)"
            if is_critical
            else "Pending Manual QA Risk Review (AI risk evaluation temporarily unavailable)"
        ),
        "initial_risk_assessment": (
            "Automated safety-keyword screening flagged potential high-risk indicators. "
            "Immediate manual QA assessment is required because the AI evaluator was unavailable."
            if is_critical
            else "Complaint details were saved successfully, but automated AI risk evaluation was temporarily unavailable. "
            "Please perform a manual QA triage review."
        ),
        "likely_root_cause": "Pending manual QA investigation (AI root cause analysis unavailable).",
    }


async def risk_assessment_node(state: ComplaintAgentState) -> ComplaintAgentState:
    """Node 3: Evaluates or validates QMS Risk Assessment (reuses single-call risk if already computed)."""
    fields = state.get("merged_fields", {}) or {}
    precomputed = state.get("risk_assessment") or {}

    if precomputed.get("severity") and precomputed.get("initial_risk_assessment"):
        raw_sev = str(precomputed.get("severity", "Major")).strip().lower()
        normalized_sev = VALID_SEVERITIES.get(raw_sev, "Major")
        cleaned_risk = {
            "severity": normalized_sev,
            "suggested_next_action": str(precomputed.get("suggested_next_action") or "Route to QA Investigation"),
            "initial_risk_assessment": str(precomputed.get("initial_risk_assessment") or ""),
            "likely_root_cause": str(precomputed.get("likely_root_cause") or ""),
        }
    else:
        try:
            raw_risk = await _get_risk_assessment_chain().ainvoke(
                {"fields": json.dumps(fields, indent=2)}
            )
            risk_res = normalize_output(raw_risk)

            raw_sev = str(risk_res.get("severity", "Major") or "Major").strip().lower()
            normalized_sev = VALID_SEVERITIES.get(raw_sev, "Major")

            cleaned_risk = {
                "severity": normalized_sev,
                "suggested_next_action": str(
                    risk_res.get("suggested_next_action") or "Route to QA Investigation"
                ),
                "initial_risk_assessment": str(
                    risk_res.get("initial_risk_assessment")
                    or "Potential impact on finished product quality. Investigation initiated."
                ),
                "likely_root_cause": str(
                    risk_res.get("likely_root_cause")
                    or "Possible primary packaging seal defect or environment exposure."
                ),
            }
        except Exception as e:
            logger.error(f"risk_assessment_node LLM failed, using deterministic safety fallback: {e}")
            cleaned_risk = _deterministic_risk_fallback(fields)
            normalized_sev = cleaned_risk["severity"]
            if not state.get("failed_node"):
                state["failed_node"] = "risk_assessment_node"

    state["risk_assessment"] = cleaned_risk

    # Set status based on severity and completeness
    has_product = bool(fields.get("product_name"))
    has_batch = bool(fields.get("batch_lot_number"))
    has_desc = bool(fields.get("complaint_description"))

    if has_product and has_batch and has_desc:
        if normalized_sev in ("Critical", "Major"):
            state["status"] = "QA Review"
        else:
            state["status"] = "Pending Triage"
    else:
        state["status"] = "In Progress"

    return state
