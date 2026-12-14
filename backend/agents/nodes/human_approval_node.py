from langgraph.types import interrupt
from agents.state import ComplaintAgentState


async def human_approval_node(state: ComplaintAgentState) -> ComplaintAgentState:
    """
    Node 5 (HITL): Pauses execution via LangGraph interrupt() when severity == 'Critical'
    so a QA Manager / Doctor can approve or reject before finalizing.
    """
    risk = state.get("risk_assessment", {}) or {}
    merged = state.get("merged_fields", {}) or {}

    decision = interrupt({
        "type": "critical_qa_approval",
        "severity": risk.get("severity", "Critical"),
        "product_name": merged.get("product_name", ""),
        "batch_lot_number": merged.get("batch_lot_number", ""),
        "suggested_next_action": risk.get("suggested_next_action", ""),
        "message": "Critical severity detected. QA Manager / Doctor approval is required before finalizing.",
    })

    approved = bool(decision.get("approved", True)) if isinstance(decision, dict) else bool(decision)
    reviewer = decision.get("reviewer", "QA Manager") if isinstance(decision, dict) else "QA Manager"

    state["requires_approval"] = False
    state["approved_by"] = reviewer

    if approved:
        state["approval_status"] = "approved"
        state["status"] = "QA Approved"
        state["assistant_message"] = (
            f"Critical complaint approved by {reviewer}. "
            "Batch hold / QA investigation workflow is now finalized."
        )
    else:
        state["approval_status"] = "rejected"
        state["status"] = "Pending QA Review"
        state["assistant_message"] = (
            f"Critical complaint escalated/returned by {reviewer} for further investigation."
        )

    return state
