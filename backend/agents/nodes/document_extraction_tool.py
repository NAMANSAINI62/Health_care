import logging
from functools import lru_cache
from typing import Dict, Any
from agents.state import ComplaintAgentState
from agents.llm import create_structured_chain
from agents.prompts import DOC_EXTRACTION_SYSTEM, DOC_EXTRACTION_USER
from agents.schemas import ALLOWED_COMPLAINT_FIELDS, ComplaintWithRiskOutput, normalize_output
from agents.utils.document_processor import process_document_structurally

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _get_document_extraction_chain():
    combined_system = (
        f"{DOC_EXTRACTION_SYSTEM.template}\n\n"
        "ALSO IN THE SAME JSON RESPONSE, include the QMS Risk Assessment keys:\n"
        "- severity: ONE of ['Minor', 'Major', 'Critical']\n"
        "- suggested_next_action: Concise QMS action item\n"
        "- initial_risk_assessment: 2-3 sentence technical risk evaluation summary\n"
        "- likely_root_cause: Technical root cause hypothesis"
    )
    return create_structured_chain(
        system_prompt_str=combined_system,
        user_prompt_str=DOC_EXTRACTION_USER.template,
        output_schema=ComplaintWithRiskOutput,
    )


async def document_extraction_tool_node(state: ComplaintAgentState) -> ComplaintAgentState:
    """Node 2C: Structurally chunks document text, extracts 12 QMS fields, and merges safely with any existing complaint fields."""
    doc_text = state.get("document_text", "")
    structural_chunks = state.get("structural_chunks", [])
    existing = state.get("existing_fields", {}) or {}
    state["tool_used"] = "document_extraction"

    # Process text structurally if structural chunks not pre-populated
    if not structural_chunks and doc_text:
        processed = process_document_structurally(doc_text)
        structural_chunks = processed.get("structural_chunks", [])
        state["structural_chunks"] = structural_chunks

    # Format document text cleanly by structural sections
    if structural_chunks:
        formatted_doc_text = "\n\n".join(
            [f"--- Section {i + 1} ---\n{chunk}" for i, chunk in enumerate(structural_chunks)]
        )
    else:
        formatted_doc_text = doc_text

    merged: Dict[str, Any] = {k: str(existing.get(k, "") or "") for k in ALLOWED_COMPLAINT_FIELDS}
    changed: Dict[str, Dict[str, Any]] = {}

    try:
        raw_extracted = await _get_document_extraction_chain().ainvoke({"doc_text": formatted_doc_text})
        extracted = normalize_output(raw_extracted)
        cleaned = {k: str(extracted.get(k, "") or "") for k in ALLOWED_COMPLAINT_FIELDS}
        if extracted.get("severity"):
            state["risk_assessment"] = {
                "severity": str(extracted.get("severity", "Major")),
                "suggested_next_action": str(extracted.get("suggested_next_action") or "Route to QA Investigation"),
                "initial_risk_assessment": str(extracted.get("initial_risk_assessment") or "Potential impact on finished product quality. Investigation initiated."),
                "likely_root_cause": str(extracted.get("likely_root_cause") or "Possible primary packaging seal defect or environment exposure."),
            }

        # Merge non-empty extracted fields onto existing fields so uploading to an existing complaint
        # never wipes out previously saved fields and produces accurate audit log diffs.
        for k, new_val in cleaned.items():
            if new_val:
                old_val = merged.get(k, "")
                if old_val != new_val:
                    changed[k] = {"old_value": old_val, "new_value": new_val}
                    merged[k] = new_val
    except Exception as e:
        logger.error(f"document_extraction_tool LLM failed, preserving raw document fallback: {e}")
        cleaned = {k: "" for k in ALLOWED_COMPLAINT_FIELDS}
        if not merged.get("complaint_description") and doc_text:
            snippet = doc_text.strip()[:1500]
            changed["complaint_description"] = {"old_value": "", "new_value": snippet}
            merged["complaint_description"] = snippet
        state["status"] = "In Progress"
        state["failed_node"] = "document_extraction_node"
        state["error"] = (
            "AI document extraction is temporarily unavailable. Any existing complaint fields were preserved "
            "and raw document text was saved for manual review. Please retry shortly."
        )

    state["extracted_fields"] = cleaned
    state["merged_fields"] = merged
    state["changed_fields"] = changed
    return state
