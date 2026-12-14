from typing import Literal
from langgraph.graph import END
from langgraph.types import Command
from agents.state import ComplaintAgentState


async def response_formatter_node(
    state: ComplaintAgentState,
) -> Command[Literal["human_approval_node", "__end__"]]:
    """Node 4: Formats confirmation/fallback message and routes Critical complaints to human_approval_node via Command."""
    tool_used = state.get("tool_used", "log_complaint")
    if tool_used == "general_qa":
        return Command(goto=END)

    error_msg = state.get("error")
    if error_msg:
        return Command(goto=END, update={"assistant_message": f"Note: {error_msg}"})

    changed = state.get("changed_fields", {}) or {}
    merged = state.get("merged_fields", {}) or {}
    risk = state.get("risk_assessment", {}) or {}
    failed_node = state.get("failed_node")

    if tool_used == "edit_complaint":
        if changed:
            items_str = ", ".join([f"'{k}' to '{v.get('new_value')}'" for k, v in changed.items()])
            msg = (
                f"Got it. I have updated the {items_str} in the form while keeping all other fields unchanged. "
                "I've also updated the Risk Assessment to reflect these changes."
            )
        else:
            msg = "Got it. I checked the complaint record. No changes were necessary based on your input."
    elif tool_used == "document_extraction":
        product = merged.get("product_name") or "the product"
        batch = merged.get("batch_lot_number") or "N/A"
        msg = (
            f"I've extracted the complaint details from the document for {product} (Batch: {batch}). "
            "The complaint form and AI risk assessment have been auto-filled."
        )
    else:
        product = merged.get("product_name") or "the product"
        severity = risk.get("severity") or "Major"
        msg = (
            f"Got it! I have logged the complaint for {product} into the system. "
            f"Risk severity evaluated as {severity}. You can review the details on the left form."
        )

    if failed_node == "risk_assessment_node":
        msg += " (AI risk evaluation was temporarily unavailable, so a safety-based fallback triage was applied for manual QA review.)"

    next_node = "human_approval_node" if risk.get("severity") == "Critical" else END
    return Command(goto=next_node, update={"assistant_message": msg})
