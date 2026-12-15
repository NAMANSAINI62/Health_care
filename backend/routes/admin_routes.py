from collections import defaultdict
from typing import List, Optional, Dict, Any
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from langgraph.types import Command

from database.connection import get_db
from database.models import Complaint, ComplaintChatMessage, ComplaintFieldAudit, User
from auth.dependencies import require_qa_manager
from schemas.complaint_schema import ApprovalRequest
from agents.graph import get_complaint_agent_graph

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/complaints")
async def list_all_complaints_for_qa(
    filter_status: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_qa_manager),
) -> List[Dict[str, Any]]:
    """QA Manager / Admin only: lists all complaints across all users with reporter metadata & audit logs."""
    stmt = (
        select(Complaint, User.username, User.email)
        .outerjoin(User, Complaint.user_id == User.id)
        .order_by(Complaint.updated_at.desc())
    )
    if filter_status == "pending":
        stmt = stmt.filter(Complaint.status == "Awaiting QA Approval")
    elif filter_status == "critical":
        stmt = stmt.filter(Complaint.severity == "Critical")

    rows = (await db.execute(stmt)).all()
    if not rows:
        return []

    cids = [r[0].id for r in rows]
    audit_res = await db.execute(
        select(ComplaintFieldAudit)
        .filter(ComplaintFieldAudit.complaint_id.in_(cids))
        .order_by(ComplaintFieldAudit.changed_at.desc())
    )
    audits_by_cid = defaultdict(list)
    for a in audit_res.scalars().all():
        audits_by_cid[a.complaint_id].append({
            "id": a.id,
            "field_name": a.field_name,
            "old_value": a.old_value,
            "new_value": a.new_value,
            "changed_by": a.changed_by,
            "changed_at": a.changed_at.isoformat() if a.changed_at else None,
        })

    output = []
    for c, rep_username, rep_email in rows:
        output.append({
            "id": c.id,
            "reporter_username": rep_username or "Unknown",
            "reporter_email": rep_email or "N/A",
            "complaint_source": c.complaint_source or "",
            "customer_name": c.customer_name or "",
            "product_name": c.product_name or "",
            "product_strength": c.product_strength or "",
            "batch_lot_number": c.batch_lot_number or "",
            "manufacturing_date": c.manufacturing_date or "",
            "expiry_date": c.expiry_date or "",
            "affected_quantity": c.affected_quantity or "",
            "complaint_category": c.complaint_category or "",
            "complaint_description": c.complaint_description or "",
            "originating_site_block": c.originating_site_block or "",
            "impacted_npm": c.impacted_npm or "",
            "extra_fields": getattr(c, "extra_fields", None) or {},
            "status": c.status or "Pending Triage",
            "severity": c.severity or "Minor",
            "suggested_next_action": c.suggested_next_action or "",
            "initial_risk_assessment": c.initial_risk_assessment or "",
            "likely_root_cause": c.likely_root_cause or "",
            "created_at": c.created_at.isoformat() if c.created_at else None,
            "updated_at": c.updated_at.isoformat() if c.updated_at else None,
            "audit_logs": audits_by_cid[c.id],
        })
    return output


@router.post("/complaints/{complaint_id}/decision")
async def qa_manager_decision(
    complaint_id: int,
    req: ApprovalRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_qa_manager),
) -> Dict[str, Any]:
    """QA Manager / Admin only: Approve or Reject a Critical complaint and log 21 CFR Part 11 audit trail."""
    res = await db.execute(select(Complaint).filter(Complaint.id == complaint_id))
    complaint_obj = res.scalar_one_or_none()
    if not complaint_obj:
        raise HTTPException(status_code=404, detail="Complaint not found")

    old_status = str(complaint_obj.status or "Awaiting QA Approval")
    new_status = "QA Approved" if req.approved else "Pending QA Review"
    decision_label = "approved" if req.approved else "rejected"

    # Resume LangGraph HITL thread if active
    try:
        owner_id = complaint_obj.user_id
        await get_complaint_agent_graph().ainvoke(
            Command(resume={"approved": req.approved, "reviewer": current_user.username}),
            config={"configurable": {"thread_id": f"user_{owner_id}_complaint_{complaint_id}"}},
        )
    except Exception:
        pass

    complaint_obj.status = new_status
    notes_suffix = f" QA Notes: {req.notes.strip()}" if req.notes and req.notes.strip() else ""
    msg = f"Critical complaint {decision_label} by QA Manager ({current_user.username}). Status updated to '{new_status}'.{notes_suffix}"

    db.add(ComplaintChatMessage(
        complaint_id=complaint_id,
        role="assistant",
        content=msg,
        tool_used="human_approval",
    ))
    db.add(ComplaintFieldAudit(
        complaint_id=complaint_id,
        field_name="status",
        old_value=old_status,
        new_value=new_status,
        changed_by=str(current_user.username)[:20],
    ))
    await db.commit()

    return {
        "complaint_id": complaint_id,
        "status": new_status,
        "decision": decision_label,
        "reviewed_by": current_user.username,
        "message": msg,
    }
