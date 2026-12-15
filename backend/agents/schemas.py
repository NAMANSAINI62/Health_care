from typing import Dict, Any, Literal
from pydantic import BaseModel, Field

ALLOWED_COMPLAINT_FIELDS = (
    "complaint_source",
    "customer_name",
    "product_name",
    "product_strength",
    "batch_lot_number",
    "manufacturing_date",
    "expiry_date",
    "affected_quantity",
    "complaint_category",
    "complaint_description",
    "originating_site_block",
    "impacted_npm",
)


class IntentOutput(BaseModel):
    intent: Literal[
        "log_complaint",
        "edit_complaint",
        "document_extraction",
        "general_qa",
        "out_of_scope",
        "prompt_injection",
    ] = "log_complaint"


class ComplaintFieldsOutput(BaseModel):
    complaint_source: str = ""
    customer_name: str = ""
    product_name: str = ""
    product_strength: str = ""
    batch_lot_number: str = ""
    manufacturing_date: str = ""
    expiry_date: str = ""
    affected_quantity: str = ""
    complaint_category: str = ""
    complaint_description: str = ""
    originating_site_block: str = ""
    impacted_npm: str = ""
    extra_fields: Dict[str, Any] = Field(default_factory=dict)


class EditComplaintOutput(BaseModel):
    updated_fields: Dict[str, Any] = Field(default_factory=dict)


class RiskAssessmentOutput(BaseModel):
    severity: Literal["Minor", "Major", "Critical"] = "Major"
    suggested_next_action: str = "Route to QA Investigation"
    initial_risk_assessment: str = "Potential impact on finished product quality. Investigation initiated."
    likely_root_cause: str = "Possible primary packaging seal defect or environment exposure."


class ComplaintWithRiskOutput(ComplaintFieldsOutput):
    """Combined single-call schema returning both 12 QMS fields and Risk Assessment."""
    severity: Literal["Minor", "Major", "Critical"] = "Major"
    suggested_next_action: str = "Route to QA Investigation"
    initial_risk_assessment: str = "Potential impact on finished product quality. Investigation initiated."
    likely_root_cause: str = "Possible primary packaging seal defect or environment exposure."


def normalize_output(result: Any) -> Dict[str, Any]:
    """Converts either a Pydantic BaseModel or a raw dict into a plain dict."""
    if isinstance(result, BaseModel):
        return result.model_dump()
    if isinstance(result, dict):
        return result
    return {}
