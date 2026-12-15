import io
import json
import base64
import logging
from typing import Optional, Dict, Any, cast
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from langchain_core.messages import HumanMessage
from langgraph.types import Command

from database.connection import get_db
from database.models import Complaint, ComplaintChatMessage, ComplaintFieldAudit, User
from schemas.complaint_schema import (
    ChatRequest, ChatResponse, ComplaintFormData, RiskAssessmentData, ApprovalRequest
)
from auth.dependencies import get_current_user, require_qa_manager
from limiter import limiter
from agents.graph import get_complaint_agent_graph
from agents.state import ComplaintAgentState
from agents.schemas import ALLOWED_COMPLAINT_FIELDS
from agents.utils.document_processor import process_document_structurally

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/complaints", tags=["chat"])


def complaint_to_dict(c: Complaint) -> dict:
    d = {field: getattr(c, field, "") or "" for field in ALLOWED_COMPLAINT_FIELDS}
    d["extra_fields"] = getattr(c, "extra_fields", None) or {}
    return d


async def _get_owned_complaint(db: AsyncSession, complaint_id: int, user_id: int) -> Complaint:
    result = await db.execute(
        select(Complaint).filter(Complaint.id == complaint_id, Complaint.user_id == user_id)
    )
    complaint_obj = result.scalar_one_or_none()
    if not complaint_obj:
        raise HTTPException(status_code=404, detail="Complaint not found")
    return complaint_obj


async def _persist_complaint_result(
    db: AsyncSession,
    current_user: User,
    complaint_obj: Optional[Complaint],
    final_state: Dict[str, Any],
    user_chat_text: str,
    default_tool: str = "log_complaint",
    default_msg: str = "Complaint processed.",
) -> ChatResponse:
    is_interrupted = bool(final_state.get("__interrupt__"))
    merged = final_state.get("merged_fields", {})
    risk = final_state.get("risk_assessment", {})
    tool_used = final_state.get("tool_used", default_tool)
    assistant_msg = final_state.get("assistant_message", default_msg)
    status = "Awaiting QA Approval" if is_interrupted else final_state.get("status", "Pending Triage")
    if is_interrupted:
        assistant_msg += " ⚠️ Critical severity detected — QA Manager / Doctor approval is required before finalizing."
    changed = final_state.get("changed_fields", {})

    extra_fields = merged.get("extra_fields") if isinstance(merged.get("extra_fields"), dict) else {}

    # Always create a new record for log_complaint so previous complaints are never overwritten
    if not complaint_obj or tool_used == "log_complaint":
        complaint_obj = Complaint(
            user_id=current_user.id,
            **{f: merged.get(f) for f in ALLOWED_COMPLAINT_FIELDS},
            extra_fields=extra_fields,
            status=status,
            severity=risk.get("severity"),
            suggested_next_action=risk.get("suggested_next_action"),
            initial_risk_assessment=risk.get("initial_risk_assessment"),
            likely_root_cause=risk.get("likely_root_cause"),
        )
        db.add(complaint_obj)
        await db.flush()
    else:
        for f in ALLOWED_COMPLAINT_FIELDS:
            if f in merged:
                setattr(complaint_obj, f, merged[f])
        if extra_fields:
            prev_extra = dict(getattr(complaint_obj, "extra_fields", None) or {})
            prev_extra.update(extra_fields)
            complaint_obj.extra_fields = prev_extra
        if risk:
            complaint_obj.status = status
            complaint_obj.severity = risk.get("severity")
            complaint_obj.suggested_next_action = risk.get("suggested_next_action")
            complaint_obj.initial_risk_assessment = risk.get("initial_risk_assessment")
            complaint_obj.likely_root_cause = risk.get("likely_root_cause")

    cid = cast(int, complaint_obj.id)
    db.add(ComplaintChatMessage(complaint_id=cid, role="user", content=user_chat_text, tool_used=tool_used))
    db.add(ComplaintChatMessage(complaint_id=cid, role="assistant", content=assistant_msg, tool_used=tool_used))

    for field_name, audit_data in changed.items():
        db.add(ComplaintFieldAudit(
            complaint_id=cid,
            field_name=field_name,
            old_value=audit_data.get("old_value"),
            new_value=audit_data.get("new_value"),
            changed_by="ai_agent",
        ))

    await db.commit()

    return ChatResponse(
        complaint_id=cid,
        form_data=ComplaintFormData(
            **{f: merged.get(f, "") for f in ALLOWED_COMPLAINT_FIELDS},
            extra_fields=getattr(complaint_obj, "extra_fields", None) or {},
        ),
        risk_assessment=RiskAssessmentData(
            severity=risk.get("severity", "Minor"),
            suggested_next_action=risk.get("suggested_next_action", ""),
            initial_risk_assessment=risk.get("initial_risk_assessment", ""),
            likely_root_cause=risk.get("likely_root_cause", ""),
        ),
        status=str(complaint_obj.status),
        assistant_message=assistant_msg,
        tool_used=tool_used,
        requires_approval=is_interrupted,
        approval_status="pending" if is_interrupted else None,
    )


@router.post("/chat", response_model=ChatResponse)
@limiter.limit("10/minute")
async def chat_with_copilot(
    request: Request,
    req: ChatRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if len(req.message) > 5000:
        raise HTTPException(status_code=400, detail="Message exceeds maximum length of 5000 characters.")

    try:
        complaint_obj = await _get_owned_complaint(db, req.complaint_id, current_user.id) if req.complaint_id else None
        existing_fields = complaint_to_dict(complaint_obj) if complaint_obj else {}

        thread_id = f"user_{current_user.id}_complaint_{req.complaint_id or 'new'}"
        initial_state = cast(ComplaintAgentState, {
            "complaint_id": req.complaint_id,
            "user_id": current_user.id,
            "messages": [HumanMessage(content=req.message)],
            "user_message": req.message,
            "document_text": None,
            "intent": None,
            "existing_fields": existing_fields,
            "extracted_fields": {},
            "merged_fields": existing_fields.copy(),
            "risk_assessment": {},
            "changed_fields": {},
            "assistant_message": "",
            "tool_used": "log_complaint",
            "status": "Pending Triage",
        })

        final_state = await get_complaint_agent_graph().ainvoke(
            initial_state, config={"configurable": {"thread_id": thread_id}}
        )

        # General Q&A: do not create blank complaints or overwrite existing risk/fields
        if final_state.get("tool_used") == "general_qa":
            assistant_msg = final_state.get("assistant_message", "Hello!")
            if complaint_obj:
                cid = cast(int, complaint_obj.id)
                db.add(ComplaintChatMessage(complaint_id=cid, role="user", content=req.message, tool_used="general_qa"))
                db.add(ComplaintChatMessage(complaint_id=cid, role="assistant", content=assistant_msg, tool_used="general_qa"))
                await db.commit()
                return ChatResponse(
                    complaint_id=cid,
                    form_data=ComplaintFormData(**existing_fields),
                    risk_assessment=RiskAssessmentData(
                        severity=str(complaint_obj.severity or "Minor"),
                        suggested_next_action=str(complaint_obj.suggested_next_action or ""),
                        initial_risk_assessment=str(complaint_obj.initial_risk_assessment or ""),
                        likely_root_cause=str(complaint_obj.likely_root_cause or ""),
                    ),
                    status=str(complaint_obj.status or "Pending Triage"),
                    assistant_message=assistant_msg,
                    tool_used="general_qa",
                )
            return ChatResponse(
                complaint_id=None,
                form_data=ComplaintFormData(),
                risk_assessment=RiskAssessmentData(severity=""),
                status="Pending Triage",
                assistant_message=assistant_msg,
                tool_used="general_qa",
            )

        return await _persist_complaint_result(
            db, current_user, complaint_obj, final_state, req.message
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error handling chat request: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error processing complaint AI request.")


NODE_LABELS = {
    "intent_router": "Understanding your request...",
    "log_complaint_node": "Extracting 12 QMS complaint fields & risk...",
    "edit_complaint_node": "Updating complaint fields & computing Part 11 diff...",
    "document_extraction_node": "Analyzing document / scanned image...",
    "general_qa_node": "Preparing Pharma QMS answer...",
    "risk_assessment_node": "Finalizing QMS risk triage...",
    "response_formatter_node": "Formatting response...",
    "human_approval_node": "Pausing for Critical QA Manager approval...",
}


@router.post("/chat/stream")
@limiter.limit("10/minute")
async def stream_chat_with_copilot(
    request: Request,
    req: ChatRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """SSE streaming endpoint emitting live LangGraph node progress + final ChatResponse."""
    if len(req.message) > 5000:
        raise HTTPException(status_code=400, detail="Message exceeds maximum length of 5000 characters.")

    complaint_obj = await _get_owned_complaint(db, req.complaint_id, current_user.id) if req.complaint_id else None
    existing_fields = complaint_to_dict(complaint_obj) if complaint_obj else {}
    thread_id = f"user_{current_user.id}_complaint_{req.complaint_id or 'new'}"

    initial_state = cast(ComplaintAgentState, {
        "complaint_id": req.complaint_id,
        "user_id": current_user.id,
        "messages": [HumanMessage(content=req.message)],
        "user_message": req.message,
        "document_text": None,
        "intent": None,
        "existing_fields": existing_fields,
        "extracted_fields": {},
        "merged_fields": existing_fields.copy(),
        "risk_assessment": {},
        "changed_fields": {},
        "assistant_message": "",
        "tool_used": "log_complaint",
        "status": "Pending Triage",
    })

    async def event_generator():
        merged_state: Dict[str, Any] = dict(initial_state)
        try:
            async for chunk in get_complaint_agent_graph().astream(
                initial_state,
                config={"configurable": {"thread_id": thread_id}},
                stream_mode="updates",
            ):
                for node_name, node_update in chunk.items():
                    if node_name == "__interrupt__":
                        merged_state["__interrupt__"] = node_update
                    elif isinstance(node_update, dict):
                        merged_state.update(node_update)
                    label = NODE_LABELS.get(node_name)
                    if label:
                        yield f"data: {json.dumps({'type': 'status', 'node': node_name, 'label': label})}\n\n"

            if merged_state.get("tool_used") == "general_qa":
                assistant_msg = merged_state.get("assistant_message", "Hello!")
                if complaint_obj:
                    cid = cast(int, complaint_obj.id)
                    db.add(ComplaintChatMessage(complaint_id=cid, role="user", content=req.message, tool_used="general_qa"))
                    db.add(ComplaintChatMessage(complaint_id=cid, role="assistant", content=assistant_msg, tool_used="general_qa"))
                    await db.commit()
                    resp = ChatResponse(
                        complaint_id=cid,
                        form_data=ComplaintFormData(**existing_fields),
                        risk_assessment=RiskAssessmentData(
                            severity=str(complaint_obj.severity or "Minor"),
                            suggested_next_action=str(complaint_obj.suggested_next_action or ""),
                            initial_risk_assessment=str(complaint_obj.initial_risk_assessment or ""),
                            likely_root_cause=str(complaint_obj.likely_root_cause or ""),
                        ),
                        status=str(complaint_obj.status or "Pending Triage"),
                        assistant_message=assistant_msg,
                        tool_used="general_qa",
                    )
                else:
                    resp = ChatResponse(
                        complaint_id=None,
                        form_data=ComplaintFormData(),
                        risk_assessment=RiskAssessmentData(severity=""),
                        status="Pending Triage",
                        assistant_message=assistant_msg,
                        tool_used="general_qa",
                    )
            else:
                resp = await _persist_complaint_result(
                    db, current_user, complaint_obj, merged_state, req.message
                )

            yield f"data: {json.dumps({'type': 'final', 'data': resp.model_dump()})}\n\n"
        except Exception as e:
            logger.error(f"Error in SSE stream: {e}", exc_info=True)
            yield f"data: {json.dumps({'type': 'error', 'detail': 'Internal server error processing complaint AI request.'})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.post("/upload", response_model=ChatResponse)
@limiter.limit("10/minute")
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    complaint_id: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    filename = file.filename or ""
    lower_name = filename.lower()
    image_exts = (".png", ".jpg", ".jpeg", ".webp")
    doc_exts = (".pdf", ".txt", ".eml", ".doc", ".docx")
    if not lower_name.endswith(doc_exts + image_exts):
        raise HTTPException(
            status_code=400,
            detail="Invalid file type. Allowed: PDF, TXT, EML, DOC, DOCX, PNG, JPG, JPEG, WEBP.",
        )

    content_bytes = await file.read()
    if len(content_bytes) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size exceeds maximum allowed limit of 10MB.")

    parsed_cid = None
    if complaint_id and str(complaint_id).strip() not in ("null", "undefined", ""):
        try:
            parsed_cid = int(complaint_id)
        except ValueError:
            parsed_cid = None

    try:
        extracted_text = ""
        doc_b64 = None
        doc_mime = file.content_type or "application/pdf"

        if lower_name.endswith(image_exts):
            doc_b64 = base64.b64encode(content_bytes).decode("ascii")
            ext_mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
            doc_mime = next((m for ext, m in ext_mime.items() if lower_name.endswith(ext)), "image/jpeg")
        elif lower_name.endswith(".pdf"):
            try:
                import pypdf
                pdf_reader = pypdf.PdfReader(io.BytesIO(content_bytes))
                extracted_text = "\n".join(p.extract_text() for p in pdf_reader.pages if p.extract_text())
            except Exception:
                extracted_text = ""
            # Scanned PDF detection: if pypdf extracted < 40 chars, send raw PDF bytes to Gemini Vision
            if len(extracted_text.strip()) < 40:
                doc_b64 = base64.b64encode(content_bytes).decode("ascii")
                doc_mime = "application/pdf"
        else:
            extracted_text = content_bytes.decode("utf-8", errors="ignore")

        if not extracted_text.strip() and not doc_b64:
            extracted_text = f"Sample Complaint File: {filename}\nExtract details cleanly."

        complaint_obj = await _get_owned_complaint(db, parsed_cid, current_user.id) if parsed_cid else None
        existing_fields = complaint_to_dict(complaint_obj) if complaint_obj else {}
        structural_chunks = process_document_structurally(extracted_text).get("structural_chunks", []) if extracted_text else []

        thread_id = f"user_{current_user.id}_complaint_{parsed_cid or 'new'}"
        initial_state = cast(ComplaintAgentState, {
            "complaint_id": parsed_cid,
            "user_id": current_user.id,
            "messages": [HumanMessage(content=f"Uploaded file: {filename}")],
            "user_message": f"Extract complaint details from document: {filename}",
            "document_text": extracted_text,
            "document_bytes_b64": doc_b64,
            "document_mime_type": doc_mime,
            "structural_chunks": structural_chunks,
            "intent": "document_extraction",
            "existing_fields": existing_fields,
            "extracted_fields": {},
            "merged_fields": existing_fields.copy(),
            "risk_assessment": {},
            "changed_fields": {},
            "assistant_message": "",
            "tool_used": "document_extraction",
            "status": "Pending Triage",
        })

        final_state = await get_complaint_agent_graph().ainvoke(
            initial_state, config={"configurable": {"thread_id": thread_id}}
        )
        return await _persist_complaint_result(
            db, current_user, complaint_obj, final_state,
            user_chat_text=f"Uploaded file: {filename}",
            default_tool="document_extraction",
            default_msg=f"Extracted details from {filename}.",
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error handling file upload request: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error processing uploaded file.")


@router.post("/{complaint_id}/approve", response_model=ChatResponse)
async def approve_critical_complaint(
    complaint_id: int,
    req: ApprovalRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_qa_manager),
):
    """Resumes an interrupted Critical complaint after QA Manager / Doctor approval or rejection."""
    complaint_obj = await _get_owned_complaint(db, complaint_id, current_user.id)
    old_status = str(complaint_obj.status or "Awaiting QA Approval")
    new_status = "QA Approved" if req.approved else "Pending QA Review"
    decision_label = "approved" if req.approved else "rejected"

    graph = get_complaint_agent_graph()
    try:
        await graph.ainvoke(
            Command(resume={"approved": req.approved, "reviewer": current_user.username}),
            config={"configurable": {"thread_id": f"user_{current_user.id}_complaint_{complaint_id}"}},
        )
    except Exception:
        pass

    complaint_obj.status = new_status
    notes_suffix = f" Notes: {req.notes.strip()}" if req.notes and req.notes.strip() else ""
    assistant_msg = f"Critical complaint {decision_label} by {current_user.username}. Status updated to '{new_status}'.{notes_suffix}"

    db.add(ComplaintChatMessage(complaint_id=complaint_id, role="assistant", content=assistant_msg, tool_used="human_approval"))
    db.add(ComplaintFieldAudit(complaint_id=complaint_id, field_name="status", old_value=old_status, new_value=new_status, changed_by=current_user.username))
    await db.commit()

    return ChatResponse(
        complaint_id=complaint_id,
        form_data=ComplaintFormData(**complaint_to_dict(complaint_obj)),
        risk_assessment=RiskAssessmentData(
            severity=str(complaint_obj.severity or "Critical"),
            suggested_next_action=str(complaint_obj.suggested_next_action or ""),
            initial_risk_assessment=str(complaint_obj.initial_risk_assessment or ""),
            likely_root_cause=str(complaint_obj.likely_root_cause or ""),
        ),
        status=new_status,
        assistant_message=assistant_msg,
        tool_used="human_approval",
        requires_approval=False,
        approval_status=decision_label,
    )
