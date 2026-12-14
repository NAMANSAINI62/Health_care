import io
import time
import logging
from typing import Optional, Dict, cast
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from database.connection import get_db
from database.models import Complaint, ComplaintChatMessage, ComplaintFieldAudit, User
from schemas.complaint_schema import (
    ChatRequest, ChatResponse, ComplaintFormData, RiskAssessmentData, ApprovalRequest
)
from auth.dependencies import get_current_user
from langchain_core.messages import HumanMessage
from langgraph.types import Command
from agents.graph import get_complaint_agent_graph
from agents.state import ComplaintAgentState
from agents.utils.document_processor import process_document_structurally

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/complaints", tags=["chat"])

FORM_FIELDS = [
    "complaint_source", "customer_name", "product_name", "product_strength",
    "batch_lot_number", "manufacturing_date", "expiry_date", "affected_quantity",
    "complaint_category", "complaint_description", "originating_site_block", "impacted_npm"
]

# Security 1: In-Memory IP Rate Limiter (Max 5 requests per minute per IP)
ip_rate_tracker: Dict[str, list] = {}
RATE_LIMIT_WINDOW = 60  # seconds
RATE_LIMIT_MAX_REQUESTS = 5

def check_rate_limit(request: Request):
    client_ip = request.client.host if request.client else "127.0.0.1"
    now = time.time()
    
    if client_ip not in ip_rate_tracker:
        ip_rate_tracker[client_ip] = []
    
    # Filter out timestamps older than rate limit window
    ip_rate_tracker[client_ip] = [t for t in ip_rate_tracker[client_ip] if now - t < RATE_LIMIT_WINDOW]
    
    if len(ip_rate_tracker[client_ip]) >= RATE_LIMIT_MAX_REQUESTS:
        raise HTTPException(status_code=429, detail="Rate limit exceeded. Maximum 5 requests per minute allowed.")
    
    ip_rate_tracker[client_ip].append(now)

def complaint_to_dict(c: Complaint) -> dict:
    return {field: getattr(c, field, "") or "" for field in FORM_FIELDS}

@router.post("/chat", response_model=ChatResponse)
async def chat_with_copilot(
    req: ChatRequest,
    raw_request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Enforce Rate Limiting
    check_rate_limit(raw_request)
    
    # Security 2: Payload Sanitization & Input Length Cap
    if len(req.message) > 5000:
        raise HTTPException(status_code=400, detail="Message exceeds maximum length of 5000 characters.")

    try:
        existing_fields = {}
        complaint_obj = None

        if req.complaint_id:
            stmt = select(Complaint).filter(
                Complaint.id == req.complaint_id,
                Complaint.user_id == current_user.id,
            )
            result = await db.execute(stmt)
            complaint_obj = result.scalar_one_or_none()
            if not complaint_obj:
                raise HTTPException(status_code=404, detail="Complaint not found")
            existing_fields = complaint_to_dict(complaint_obj)

        thread_id = f"user_{current_user.id}_complaint_{req.complaint_id or 'new'}"
        graph = get_complaint_agent_graph()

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
            "status": "Pending Triage"
        })

        # Run LangGraph pipeline asynchronously with Postgres checkpointer
        final_state = await graph.ainvoke(
            initial_state,
            config={"configurable": {"thread_id": thread_id}},
        )

        is_interrupted = bool(final_state.get("__interrupt__"))
        merged = final_state.get("merged_fields", {})
        risk = final_state.get("risk_assessment", {})
        tool_used = final_state.get("tool_used", "log_complaint")
        assistant_msg = final_state.get("assistant_message", "Complaint processed.")
        status = "Awaiting QA Approval" if is_interrupted else final_state.get("status", "Pending Triage")
        if is_interrupted:
            assistant_msg += " ⚠️ Critical severity detected — QA Manager / Doctor approval is required before finalizing."
        changed = final_state.get("changed_fields", {})

        # General Q&A: do not create blank complaints or overwrite existing risk/fields
        if tool_used == "general_qa":
            if complaint_obj:
                complaint_db_id = cast(int, complaint_obj.id)
                db.add(ComplaintChatMessage(complaint_id=complaint_db_id, role="user", content=req.message, tool_used=tool_used))
                db.add(ComplaintChatMessage(complaint_id=complaint_db_id, role="assistant", content=assistant_msg, tool_used=tool_used))
                await db.commit()
                return ChatResponse(
                    complaint_id=complaint_db_id,
                    form_data=ComplaintFormData(**existing_fields),
                    risk_assessment=RiskAssessmentData(
                        severity=str(complaint_obj.severity or "Minor"),
                        suggested_next_action=str(complaint_obj.suggested_next_action or ""),
                        initial_risk_assessment=str(complaint_obj.initial_risk_assessment or ""),
                        likely_root_cause=str(complaint_obj.likely_root_cause or ""),
                    ),
                    status=str(complaint_obj.status or "Pending Triage"),
                    assistant_message=assistant_msg,
                    tool_used=tool_used,
                )
            return ChatResponse(
                complaint_id=None,
                form_data=ComplaintFormData(),
                risk_assessment=RiskAssessmentData(severity=""),
                status="Pending Triage",
                assistant_message=assistant_msg,
                tool_used=tool_used,
            )

        # Database Persistence: always create a new record for log_complaint so previous complaints are never overwritten
        if not complaint_obj or tool_used == "log_complaint":
            complaint_obj = Complaint(
                user_id=current_user.id,
                complaint_source=merged.get("complaint_source"),
                customer_name=merged.get("customer_name"),
                product_name=merged.get("product_name"),
                product_strength=merged.get("product_strength"),
                batch_lot_number=merged.get("batch_lot_number"),
                manufacturing_date=merged.get("manufacturing_date"),
                expiry_date=merged.get("expiry_date"),
                affected_quantity=merged.get("affected_quantity"),
                complaint_category=merged.get("complaint_category"),
                complaint_description=merged.get("complaint_description"),
                originating_site_block=merged.get("originating_site_block"),
                impacted_npm=merged.get("impacted_npm"),
                status=status,
                severity=risk.get("severity"),
                suggested_next_action=risk.get("suggested_next_action"),
                initial_risk_assessment=risk.get("initial_risk_assessment"),
                likely_root_cause=risk.get("likely_root_cause")
            )
            db.add(complaint_obj)
            await db.flush()
        else:
            for f in FORM_FIELDS:
                if f in merged:
                    setattr(complaint_obj, f, merged[f])
            if risk:
                complaint_obj.status = status
                complaint_obj.severity = risk.get("severity")
                complaint_obj.suggested_next_action = risk.get("suggested_next_action")
                complaint_obj.initial_risk_assessment = risk.get("initial_risk_assessment")
                complaint_obj.likely_root_cause = risk.get("likely_root_cause")

        complaint_db_id = cast(int, complaint_obj.id)

        # Chat history
        db.add(ComplaintChatMessage(complaint_id=complaint_db_id, role="user", content=req.message, tool_used=tool_used))
        db.add(ComplaintChatMessage(complaint_id=complaint_db_id, role="assistant", content=assistant_msg, tool_used=tool_used))

        # Audit Logs
        for field_name, audit_data in changed.items():
            db.add(ComplaintFieldAudit(
                complaint_id=complaint_db_id,
                field_name=field_name,
                old_value=audit_data.get("old_value"),
                new_value=audit_data.get("new_value"),
                changed_by="ai_agent"
            ))

        await db.commit()

        form_data_obj = ComplaintFormData(**{f: merged.get(f, "") for f in FORM_FIELDS})
        risk_obj = RiskAssessmentData(
            severity=risk.get("severity", "Minor"),
            suggested_next_action=risk.get("suggested_next_action", ""),
            initial_risk_assessment=risk.get("initial_risk_assessment", ""),
            likely_root_cause=risk.get("likely_root_cause", "")
        )

        return ChatResponse(
            complaint_id=complaint_db_id,
            form_data=form_data_obj,
            risk_assessment=risk_obj,
            status=str(complaint_obj.status),
            assistant_message=assistant_msg,
            tool_used=tool_used,
            requires_approval=is_interrupted,
            approval_status="pending" if is_interrupted else None,
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error handling chat request: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error processing complaint AI request.")


@router.post("/upload", response_model=ChatResponse)
async def upload_document(
    raw_request: Request,
    file: UploadFile = File(...),
    complaint_id: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    check_rate_limit(raw_request)

    filename = file.filename or ""
    doc_extensions = (".pdf", ".txt", ".eml", ".doc", ".docx")

    if not filename.lower().endswith(doc_extensions):
        raise HTTPException(status_code=400, detail="Invalid file type. Only PDF, TXT, EML, DOC, and DOCX documents are allowed.")

    content_bytes = await file.read()
    MAX_FILE_SIZE = 5 * 1024 * 1024  # 5MB
    if len(content_bytes) > MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail="File size exceeds maximum allowed limit of 5MB.")

    parsed_cid = None
    if complaint_id and str(complaint_id).strip() not in ("null", "undefined", ""):
        try:
            parsed_cid = int(complaint_id)
        except ValueError:
            parsed_cid = None

    extracted_text = ""
    try:
        if filename.lower().endswith(".pdf"):
            try:
                import pypdf
                pdf_reader = pypdf.PdfReader(io.BytesIO(content_bytes))
                text_pages = [page.extract_text() for page in pdf_reader.pages if page.extract_text()]
                extracted_text = "\n".join(text_pages)
            except Exception:
                extracted_text = content_bytes.decode("utf-8", errors="ignore")
        else:
            extracted_text = content_bytes.decode("utf-8", errors="ignore")

        if not extracted_text.strip():
            extracted_text = f"Sample Complaint File: {filename}\nExtract details cleanly."

        existing_fields = {}
        complaint_obj = None
        if parsed_cid:
            stmt = select(Complaint).filter(
                Complaint.id == parsed_cid,
                Complaint.user_id == current_user.id,
            )
            result = await db.execute(stmt)
            complaint_obj = result.scalar_one_or_none()
            if not complaint_obj:
                raise HTTPException(status_code=404, detail="Complaint not found")
            existing_fields = complaint_to_dict(complaint_obj)

        # Structure based chunking & local embeddings
        processed_doc = process_document_structurally(extracted_text)
        structural_chunks = processed_doc.get("structural_chunks", [])

        thread_id = f"user_{current_user.id}_complaint_{parsed_cid or 'new'}"
        graph = get_complaint_agent_graph()

        initial_state = cast(ComplaintAgentState, {
            "complaint_id": parsed_cid,
            "user_id": current_user.id,
            "messages": [HumanMessage(content=f"Uploaded file: {filename}")],
            "user_message": f"Extract complaint details from document: {filename}",
            "document_text": extracted_text,
            "structural_chunks": structural_chunks,
            "intent": "document_extraction",
            "existing_fields": existing_fields,
            "extracted_fields": {},
            "merged_fields": existing_fields.copy(),
            "risk_assessment": {},
            "changed_fields": {},
            "assistant_message": "",
            "tool_used": "document_extraction",
            "status": "Pending Triage"
        })

        final_state = await graph.ainvoke(
            initial_state,
            config={"configurable": {"thread_id": thread_id}},
        )

        is_interrupted = bool(final_state.get("__interrupt__"))
        merged = final_state.get("merged_fields", {})
        risk = final_state.get("risk_assessment", {})
        tool_used = "document_extraction"
        assistant_msg = final_state.get("assistant_message", f"Extracted details from {filename}.")
        status = "Awaiting QA Approval" if is_interrupted else final_state.get("status", "Pending Triage")
        if is_interrupted:
            assistant_msg += " ⚠️ Critical severity detected — QA Manager / Doctor approval is required before finalizing."
        changed = final_state.get("changed_fields", {})

        if not complaint_obj:
            complaint_obj = Complaint(
                user_id=current_user.id,
                complaint_source=merged.get("complaint_source"),
                customer_name=merged.get("customer_name"),
                product_name=merged.get("product_name"),
                product_strength=merged.get("product_strength"),
                batch_lot_number=merged.get("batch_lot_number"),
                manufacturing_date=merged.get("manufacturing_date"),
                expiry_date=merged.get("expiry_date"),
                affected_quantity=merged.get("affected_quantity"),
                complaint_category=merged.get("complaint_category"),
                complaint_description=merged.get("complaint_description"),
                originating_site_block=merged.get("originating_site_block"),
                impacted_npm=merged.get("impacted_npm"),
                status=status,
                severity=risk.get("severity"),
                suggested_next_action=risk.get("suggested_next_action"),
                initial_risk_assessment=risk.get("initial_risk_assessment"),
                likely_root_cause=risk.get("likely_root_cause")
            )
            db.add(complaint_obj)
            await db.flush()
        else:
            for f in FORM_FIELDS:
                if f in merged:
                    setattr(complaint_obj, f, merged[f])
            if risk:
                complaint_obj.status = status
                complaint_obj.severity = risk.get("severity")
                complaint_obj.suggested_next_action = risk.get("suggested_next_action")
                complaint_obj.initial_risk_assessment = risk.get("initial_risk_assessment")
                complaint_obj.likely_root_cause = risk.get("likely_root_cause")

        complaint_id_value = cast(int, complaint_obj.id)
        db.add(ComplaintChatMessage(complaint_id=complaint_id_value, role="user", content=f"Uploaded file: {filename}", tool_used=tool_used))
        db.add(ComplaintChatMessage(complaint_id=complaint_id_value, role="assistant", content=assistant_msg, tool_used=tool_used))

        for field_name, audit_data in changed.items():
            db.add(ComplaintFieldAudit(
                complaint_id=complaint_id_value,
                field_name=field_name,
                old_value=audit_data.get("old_value"),
                new_value=audit_data.get("new_value"),
                changed_by="ai_agent"
            ))

        await db.commit()

        form_data_obj = ComplaintFormData(**{f: merged.get(f, "") for f in FORM_FIELDS})
        risk_obj = RiskAssessmentData(
            severity=risk.get("severity", "Minor"),
            suggested_next_action=risk.get("suggested_next_action", ""),
            initial_risk_assessment=risk.get("initial_risk_assessment", ""),
            likely_root_cause=risk.get("likely_root_cause", "")
        )

        return ChatResponse(
            complaint_id=complaint_id_value,
            form_data=form_data_obj,
            risk_assessment=risk_obj,
            status=str(complaint_obj.status),
            assistant_message=assistant_msg,
            tool_used=tool_used,
            requires_approval=is_interrupted,
            approval_status="pending" if is_interrupted else None,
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
    current_user: User = Depends(get_current_user),
):
    """Resumes an interrupted Critical complaint after QA Manager / Doctor approval or rejection."""
    stmt = select(Complaint).filter(
        Complaint.id == complaint_id,
        Complaint.user_id == current_user.id,
    )
    result = await db.execute(stmt)
    complaint_obj = result.scalar_one_or_none()
    if not complaint_obj:
        raise HTTPException(status_code=404, detail="Complaint not found")

    old_status = str(complaint_obj.status or "Awaiting QA Approval")
    new_status = "QA Approved" if req.approved else "Pending QA Review"
    decision_label = "approved" if req.approved else "rejected"

    graph = get_complaint_agent_graph()
    for tid in (f"user_{current_user.id}_complaint_{complaint_id}", f"user_{current_user.id}_complaint_new"):
        try:
            resumed = await graph.ainvoke(
                Command(resume={"approved": req.approved, "reviewer": current_user.username}),
                config={"configurable": {"thread_id": tid}},
            )
            if resumed and resumed.get("approval_status"):
                new_status = resumed.get("status", new_status)
                break
        except Exception:
            continue

    complaint_obj.status = new_status
    notes_suffix = f" Notes: {req.notes.strip()}" if req.notes and req.notes.strip() else ""
    assistant_msg = (
        f"Critical complaint {decision_label} by {current_user.username}. "
        f"Status updated to '{new_status}'.{notes_suffix}"
    )

    db.add(ComplaintChatMessage(
        complaint_id=complaint_id,
        role="assistant",
        content=assistant_msg,
        tool_used="human_approval",
    ))
    db.add(ComplaintFieldAudit(
        complaint_id=complaint_id,
        field_name="status",
        old_value=old_status,
        new_value=new_status,
        changed_by=current_user.username,
    ))
    await db.commit()

    existing_fields = complaint_to_dict(complaint_obj)
    return ChatResponse(
        complaint_id=complaint_id,
        form_data=ComplaintFormData(**existing_fields),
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

