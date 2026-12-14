from langgraph.graph import StateGraph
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

# Create State Graph — every node returns Command(goto=..., update=...) for clean, self-contained routing
workflow = StateGraph(ComplaintAgentState)

workflow.add_node("intent_router", intent_router_node, retry_policy=LLM_RETRY_POLICY)
workflow.add_node("log_complaint_node", log_complaint_tool_node, retry_policy=LLM_RETRY_POLICY)
workflow.add_node("edit_complaint_node", edit_complaint_tool_node, retry_policy=LLM_RETRY_POLICY)
workflow.add_node("document_extraction_node", document_extraction_tool_node, retry_policy=LLM_RETRY_POLICY)
workflow.add_node("general_qa_node", general_qa_node, retry_policy=LLM_RETRY_POLICY)
workflow.add_node("risk_assessment_node", risk_assessment_node, retry_policy=LLM_RETRY_POLICY)
workflow.add_node("response_formatter_node", response_formatter_node)
workflow.add_node("human_approval_node", human_approval_node)

workflow.set_entry_point("intent_router")

_compiled_graph = None


def get_complaint_agent_graph():
    """Returns the compiled LangGraph workflow bound to the active checkpointer."""
    global _compiled_graph
    if _compiled_graph is None:
        _compiled_graph = workflow.compile(checkpointer=get_checkpointer())
    return _compiled_graph


# Backward-compatible export
complaint_agent_graph = workflow.compile()
