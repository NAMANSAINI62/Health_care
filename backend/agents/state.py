from pydantic import BaseModel, Field
from typing import Optional, Dict, Any, List, Annotated
from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class ComplaintAgentState(BaseModel):
    complaint_id: Optional[int] = None
    user_id: Optional[int] = None
    messages: Annotated[List[AnyMessage], add_messages] = Field(default_factory=list)
    user_message: str = ""
    document_text: Optional[str] = None
    document_bytes_b64: Optional[str] = None
    document_mime_type: Optional[str] = None
    structural_chunks: Optional[Any] = None
    intent: Optional[str] = None
    existing_fields: Dict[str, Any] = Field(default_factory=dict)
    extracted_fields: Dict[str, Any] = Field(default_factory=dict)
    merged_fields: Dict[str, Any] = Field(default_factory=dict)
    changed_fields: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    risk_assessment: Dict[str, Any] = Field(default_factory=dict)
    assistant_message: str = ""
    tool_used: str = "log_complaint"
    status: str = "Pending Triage"
    requires_approval: bool = False
    approval_status: Optional[str] = None  # None | 'pending' | 'approved' | 'rejected'
    approved_by: Optional[str] = None
    error: Optional[str] = None
    failed_node: Optional[str] = None

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)

    def __getitem__(self, item: str) -> Any:
        return getattr(self, item)

    def __setitem__(self, key: str, value: Any) -> None:
        setattr(self, key, value)
