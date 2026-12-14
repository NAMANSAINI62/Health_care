from langgraph.graph import StateGraph, END
from langgraph.types import RetryPolicy
from agents.state import ComplaintAgentState
from agents.checkpointer import get_checkpointer
from agents.nodes.intent_router import intent_router_node
from agents.nodes.log_complaint_tool import log_complaint_tool_node
from agents.nodes.edit_complaint_tool import edit_complaint_tool_node
from agents.nodes.document_extraction_tool import document_extraction_tool_node
from agents.nodes.general_qa_node import general_qa_node
from agents.nodes.risk_assessment_node import risk_assessment_node
from agents.nodes.response_formatter import response_formatter_node
from agents.nodes.human_approval_node import human_approval_node

# Automatic retry policy for transient errors on LLM-backed nodes
LLM_RETRY_POLICY = RetryPolicy(max_attempts=2, backoff_factor=2.0)


def route_intent(state: ComplaintAgentState) -> str:
    intent = state.get("intent", "log_complaint")
    if intent == "edit_complaint":
        return "edit_complaint_node"
    elif intent == "document_extraction":
        return "document_extraction_node"
    elif intent == "general_qa":
        return "general_qa_node"
    else:
        return "log_complaint_node"


def route_after_edit(state: ComplaintAgentState) -> str:
    """If edit_complaint_node failed, skip risk_assessment_node and return a clean error message directly."""
    if state.get("error"):
        return "response_formatter_node"
    return "risk_assessment_node"


def route_after_formatter(state: ComplaintAgentState) -> str:
    """Pause for Human-in-the-Loop QA Manager / Doctor approval when severity is Critical."""
    if state.get("error"):
        return END
    risk = state.get("risk_assessment", {}) or {}
    if risk.get("severity") == "Critical":
        return "human_approval_node"
    return END


# Create State Graph
workflow = StateGraph(ComplaintAgentState)

# Add Nodes (LLM nodes wrapped with RetryPolicy + internal graceful fallbacks)
workflow.add_node("intent_router", intent_router_node, retry_policy=LLM_RETRY_POLICY)
workflow.add_node("log_complaint_node", log_complaint_tool_node, retry_policy=LLM_RETRY_POLICY)
workflow.add_node("edit_complaint_node", edit_complaint_tool_node, retry_policy=LLM_RETRY_POLICY)
workflow.add_node("document_extraction_node", document_extraction_tool_node, retry_policy=LLM_RETRY_POLICY)
workflow.add_node("general_qa_node", general_qa_node, retry_policy=LLM_RETRY_POLICY)
workflow.add_node("risk_assessment_node", risk_assessment_node, retry_policy=LLM_RETRY_POLICY)
workflow.add_node("response_formatter_node", response_formatter_node)
workflow.add_node("human_approval_node", human_approval_node)

workflow.set_entry_point("intent_router")

workflow.add_conditional_edges(
    "intent_router",
    route_intent,
    {
        "log_complaint_node": "log_complaint_node",
        "edit_complaint_node": "edit_complaint_node",
        "document_extraction_node": "document_extraction_node",
        "general_qa_node": "general_qa_node",
    },
)

# Connect Complaint/Extraction Tools to Shared Risk Assessment Node
workflow.add_edge("log_complaint_node", "risk_assessment_node")
workflow.add_edge("document_extraction_node", "risk_assessment_node")

# Edit node skips Risk Assessment if edit failed so existing risk/fields stay untouched
workflow.add_conditional_edges(
    "edit_complaint_node",
    route_after_edit,
    {
        "risk_assessment_node": "risk_assessment_node",
        "response_formatter_node": "response_formatter_node",
    },
)

# General Q&A bypasses Risk Assessment & Response Formatter directly to END
workflow.add_edge("general_qa_node", END)

# Connect Risk Assessment to Response Formatter
workflow.add_edge("risk_assessment_node", "response_formatter_node")

# Critical complaints pause at human_approval_node via interrupt()
workflow.add_conditional_edges(
    "response_formatter_node",
    route_after_formatter,
    {
        "human_approval_node": "human_approval_node",
        END: END,
    },
)
workflow.add_edge("human_approval_node", END)

_compiled_graph = None


def get_complaint_agent_graph():
    """Returns the compiled LangGraph workflow bound to the active checkpointer."""
    global _compiled_graph
    if _compiled_graph is None:
        _compiled_graph = workflow.compile(checkpointer=get_checkpointer())
    return _compiled_graph


# Backward-compatible export
complaint_agent_graph = workflow.compile()
