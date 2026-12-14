from collections import defaultdict
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from typing import List
from database.connection import get_db
from database.models import Complaint, ComplaintChatMessage, ComplaintFieldAudit, User
from schemas.complaint_schema import ComplaintRead, AuditLogRead
from auth.dependencies import get_current_user

router = APIRouter(prefix="/api/complaints", tags=["complaints"])


@router.get("", response_model=List[ComplaintRead])
async def list_complaints(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    stmt = (
        select(Complaint)
        .filter(Complaint.user_id == current_user.id)
        .order_by(Complaint.updated_at.desc())
    )
    result = await db.execute(stmt)
    complaints = result.scalars().all()

    if not complaints:
        return []

    # Eliminate N+1 queries: fetch all related chat messages & audit logs in 2 bulk IN queries
    complaint_ids = [c.id for c in complaints]

    chat_res = await db.execute(
        select(ComplaintChatMessage)
        .filter(ComplaintChatMessage.complaint_id.in_(complaint_ids))
        .order_by(ComplaintChatMessage.created_at.asc())
    )
    chats_by_cid = defaultdict(list)
    for msg in chat_res.scalars().all():
        chats_by_cid[msg.complaint_id].append(msg)

    audit_res = await db.execute(
        select(ComplaintFieldAudit)
        .filter(ComplaintFieldAudit.complaint_id.in_(complaint_ids))
        .order_by(ComplaintFieldAudit.changed_at.desc())
    )
    audits_by_cid = defaultdict(list)
    for audit in audit_res.scalars().all():
        audits_by_cid[audit.complaint_id].append(audit)

    for c in complaints:
        c.chat_messages = chats_by_cid[c.id]
        c.audit_logs = audits_by_cid[c.id]

    return complaints


@router.get("/{complaint_id}", response_model=ComplaintRead)
async def get_complaint(
    complaint_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    stmt = select(Complaint).filter(
        Complaint.id == complaint_id,
        Complaint.user_id == current_user.id,
    )
    result = await db.execute(stmt)
    complaint = result.scalar_one_or_none()
    if not complaint:
        raise HTTPException(status_code=404, detail="Complaint not found")

    chat_res = await db.execute(
        select(ComplaintChatMessage)
        .filter(ComplaintChatMessage.complaint_id == complaint.id)
        .order_by(ComplaintChatMessage.created_at.asc())
    )
    complaint.chat_messages = chat_res.scalars().all()

    audit_res = await db.execute(
        select(ComplaintFieldAudit)
        .filter(ComplaintFieldAudit.complaint_id == complaint.id)
        .order_by(ComplaintFieldAudit.changed_at.desc())
    )
    complaint.audit_logs = audit_res.scalars().all()

    return complaint


@router.get("/{complaint_id}/audit", response_model=List[AuditLogRead])
async def get_complaint_audit(
    complaint_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    owner_res = await db.execute(
        select(Complaint.id).filter(
            Complaint.id == complaint_id,
            Complaint.user_id == current_user.id,
        )
    )
    if not owner_res.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Complaint not found")

    result = await db.execute(
        select(ComplaintFieldAudit)
        .filter(ComplaintFieldAudit.complaint_id == complaint_id)
        .order_by(ComplaintFieldAudit.changed_at.desc())
    )
    return result.scalars().all()
