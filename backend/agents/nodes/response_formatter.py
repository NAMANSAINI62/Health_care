from agents.state import ComplaintAgentState


async def response_formatter_node(state: ComplaintAgentState) -> ComplaintAgentState:
    """Node 4: Generates the natural confirmation message describing what fields were extracted/updated, or a clean fallback warning."""
    tool_used = state.get("tool_used", "log_complaint")

    if tool_used == "general_qa":
        return state

    error_msg = state.get("error")
    if error_msg:
        state["assistant_message"] = f"Note: {error_msg}"
        return state

    changed = state.get("changed_fields", {}) or {}
    merged = state.get("merged_fields", {}) or {}
    risk = state.get("risk_assessment", {}) or {}
    failed_node = state.get("failed_node")

    if tool_used == "edit_complaint":
        if changed:
            items_str = ", ".join(
                [f"'{k}' to '{v.get('new_value')}'" for k, v in changed.items()]
            )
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

    state["assistant_message"] = msg
    return state
