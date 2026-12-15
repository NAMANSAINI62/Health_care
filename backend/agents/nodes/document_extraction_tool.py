import asyncio
import logging
from functools import lru_cache
from typing import Dict, Any, List, Literal
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.types import Command
from agents.state import ComplaintAgentState
from agents.llm import create_structured_chain, _get_base_clients
from agents.prompts import DOC_EXTRACTION_SYSTEM, DOC_EXTRACTION_USER
from agents.schemas import ALLOWED_COMPLAINT_FIELDS, ComplaintWithRiskOutput, normalize_output
from agents.utils.document_processor import process_document_structurally

logger = logging.getLogger(__name__)

SEVERITY_RANK = {"Minor": 1, "Major": 2, "Critical": 3}
MAP_REDUCE_CHAR_LIMIT = 4000


def _combined_doc_system_prompt() -> str:
    return (
        f"{DOC_EXTRACTION_SYSTEM.template}\n\n"
        "ALSO IN THE SAME JSON RESPONSE, include the QMS Risk Assessment keys:\n"
        "- severity: ONE of ['Minor', 'Major', 'Critical']\n"
        "- suggested_next_action: Concise QMS action item\n"
        "- initial_risk_assessment: 2-3 sentence technical risk evaluation summary\n"
        "- likely_root_cause: Technical root cause hypothesis"
    )


@lru_cache(maxsize=1)
def _get_document_extraction_chain():
    return create_structured_chain(
        system_prompt_str=_combined_doc_system_prompt(),
        user_prompt_str=DOC_EXTRACTION_USER.template,
        output_schema=ComplaintWithRiskOutput,
    )


def _batch_chunks(chunks: List[str], max_chars: int = MAP_REDUCE_CHAR_LIMIT) -> List[str]:
    """Groups structural chunks into balanced batches for parallel Map-Reduce extraction."""
    batches: List[str] = []
    current = ""
    for i, chunk in enumerate(chunks):
        piece = f"--- Section {i + 1} ---\n{chunk}"
        if current and len(current) + len(piece) > max_chars:
            batches.append(current)
            current = piece
        else:
            current = f"{current}\n\n{piece}" if current else piece
    if current:
        batches.append(current)
    return batches


def _merge_extracted_results(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Reduces multiple chunk extractions into one unified 12-field + highest-severity risk dict."""
    merged: Dict[str, Any] = {k: "" for k in ALLOWED_COMPLAINT_FIELDS}
    best_risk: Dict[str, Any] = {}
    best_rank = 0

    for item in results:
        for k in ALLOWED_COMPLAINT_FIELDS:
            val = str(item.get(k, "") or "").strip()
            if not val:
                continue
            if k == "complaint_description":
                if len(val) > len(merged[k]):
                    merged[k] = val
            elif not merged[k]:
                merged[k] = val

        sev = str(item.get("severity", "") or "").strip().capitalize()
        rank = SEVERITY_RANK.get(sev, 0)
        if rank > best_rank:
            best_rank = rank
            best_risk = {
                "severity": sev,
                "suggested_next_action": str(item.get("suggested_next_action") or "Route to QA Investigation"),
                "initial_risk_assessment": str(item.get("initial_risk_assessment") or "Potential impact on finished product quality."),
                "likely_root_cause": str(item.get("likely_root_cause") or "Possible packaging or process defect."),
            }

    if best_risk:
        merged.update(best_risk)
    return merged


async def _extract_with_gemini_vision(b64_data: str, mime_type: str) -> Dict[str, Any]:
    """Extracts 12 QMS fields + Risk directly from a scanned PDF or image using Gemini Vision."""
    _, gemini_llm = _get_base_clients()
    if not gemini_llm:
        raise RuntimeError("Gemini client is required for scanned PDF / image vision extraction.")

    vision_llm = gemini_llm.with_structured_output(ComplaintWithRiskOutput)
    msg = HumanMessage(
        content=[
            {"type": "text", "text": "Extract all 12 pharmaceutical complaint fields and QMS risk assessment from this attached document/image."},
            {"type": "media", "mime_type": mime_type, "data": b64_data},
        ]
    )
    raw = await vision_llm.ainvoke([SystemMessage(content=_combined_doc_system_prompt()), msg])
    return normalize_output(raw)


async def document_extraction_tool_node(
    state: ComplaintAgentState,
) -> Command[Literal["risk_assessment_node"]]:
    """Node 2C: Supports Scanned PDFs/Images (Gemini Vision) AND 10+ Page PDFs (Parallel Map-Reduce)."""
    doc_text = state.get("document_text", "") or ""
    doc_b64 = state.get("document_bytes_b64")
    doc_mime = state.get("document_mime_type") or "application/pdf"
    structural_chunks = state.get("structural_chunks", []) or []
    existing = state.get("existing_fields", {}) or {}
    update: Dict[str, Any] = {"tool_used": "document_extraction"}

    merged: Dict[str, Any] = {k: str(existing.get(k, "") or "") for k in ALLOWED_COMPLAINT_FIELDS}
    changed: Dict[str, Dict[str, Any]] = {}

    try:
        if doc_b64:
            # Path A: Scanned PDF or Image -> Multimodal Gemini Vision
            extracted = await _extract_with_gemini_vision(doc_b64, doc_mime)
        else:
            if not structural_chunks and doc_text:
                structural_chunks = process_document_structurally(doc_text).get("structural_chunks", [])
                update["structural_chunks"] = structural_chunks

            batches = _batch_chunks(structural_chunks) if structural_chunks else [doc_text]
            chain = _get_document_extraction_chain()

            if len(batches) > 1:
                # Path B: Large 10+ page document -> Parallel Map-Reduce (capped at 2 concurrent calls)
                sem = asyncio.Semaphore(2)

                async def _run_batch(batch_text: str):
                    async with sem:
                        return await chain.ainvoke({"doc_text": batch_text})

                raw_results = await asyncio.gather(
                    *[_run_batch(batch) for batch in batches],
                    return_exceptions=True,
                )
                valid_dicts = [
                    normalize_output(r) for r in raw_results if not isinstance(r, Exception)
                ]
                if not valid_dicts:
                    raise RuntimeError("All Map-Reduce document extraction batches failed.")
                extracted = _merge_extracted_results(valid_dicts)
            else:
                # Path C: Standard single-batch document
                raw_extracted = await chain.ainvoke({"doc_text": batches[0]})
                extracted = normalize_output(raw_extracted)

        cleaned = {k: str(extracted.get(k, "") or "") for k in ALLOWED_COMPLAINT_FIELDS}
        if extracted.get("severity"):
            update["risk_assessment"] = {
                "severity": str(extracted.get("severity", "Major")),
                "suggested_next_action": str(extracted.get("suggested_next_action") or "Route to QA Investigation"),
                "initial_risk_assessment": str(extracted.get("initial_risk_assessment") or "Potential impact on finished product quality. Investigation initiated."),
                "likely_root_cause": str(extracted.get("likely_root_cause") or "Possible primary packaging seal defect or environment exposure."),
            }

        for k, new_val in cleaned.items():
            if new_val:
                old_val = merged.get(k, "")
                if old_val != new_val:
                    changed[k] = {"old_value": old_val, "new_value": new_val}
                    merged[k] = new_val
    except Exception as e:
        logger.error(f"document_extraction_tool failed, preserving raw fallback: {e}")
        cleaned = {k: "" for k in ALLOWED_COMPLAINT_FIELDS}
        if not merged.get("complaint_description") and doc_text:
            snippet = doc_text.strip()[:1500]
            changed["complaint_description"] = {"old_value": "", "new_value": snippet}
            merged["complaint_description"] = snippet
        update["status"] = "In Progress"
        update["failed_node"] = "document_extraction_node"
        update["error"] = (
            "AI document extraction is temporarily unavailable. Any existing complaint fields were preserved "
            "and raw document text was saved for manual review. Please retry shortly."
        )

    update["extracted_fields"] = cleaned
    update["merged_fields"] = merged
    update["changed_fields"] = changed
    return Command(goto="risk_assessment_node", update=update)
