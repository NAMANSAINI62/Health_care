from typing import Literal
from langgraph.graph import END
from langgraph.types import Command, interrupt
from agents.state import ComplaintAgentState


async def human_approval_node(
    state: ComplaintAgentState,
) -> Command[Literal["__end__"]]:
    """Node 5 (HITL): Pauses Critical complaints via LangGraph interrupt() until QA Manager / Doctor approves or rejects."""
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

    if approved:
        return Command(
            goto=END,
            update={
                "requires_approval": False,
                "approved_by": reviewer,
                "approval_status": "approved",
                "status": "QA Approved",
                "assistant_message": (
                    f"Critical complaint approved by {reviewer}. "
                    "Batch hold / QA investigation workflow is now finalized."
                ),
            },
        )

    return Command(
        goto=END,
        update={
            "requires_approval": False,
            "approved_by": reviewer,
            "approval_status": "rejected",
            "status": "Pending QA Review",
            "assistant_message": (
                f"Critical complaint escalated/returned by {reviewer} for further investigation."
            ),
        },
    )
