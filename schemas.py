"""Pydantic schemas for request/response validation."""
from datetime import datetime
from typing import Optional
from enum import Enum
from pydantic import BaseModel, EmailStr, Field


class Segment(str, Enum):
    SMB = "SMB"
    Mid = "Mid"
    Enterprise = "Enterprise"


class Persona(str, Enum):
    Founder = "Founder"
    RevOps = "RevOps"
    Sales = "Sales"
    Marketing = "Marketing"


class Source(str, Enum):
    inbound = "inbound"
    outbound = "outbound"
    referral = "referral"
    partner = "partner"


class EventType(str, Enum):
    pricing_visit = "pricing_visit"
    demo_request = "demo_request"
    webinar_signup = "webinar_signup"
    email_reply = "email_reply"


# Request schemas
class LeadCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    email: EmailStr
    company: Optional[str] = None
    segment: Segment
    persona: Persona
    source: Source
    pricing_page_visits: int = Field(default=0, ge=0, le=10)
    demo_requested: bool = False
    email_replies: int = Field(default=0, ge=0, le=5)
    notes: Optional[str] = None


class EventCreate(BaseModel):
    lead_id: str
    event_type: EventType


class AccountCreate(BaseModel):
    account_name: str = Field(..., min_length=1, max_length=255)
    last_active_days: int = Field(default=0, ge=0)
    tickets_last_7d: int = Field(default=0, ge=0)
    payment_failed: bool = False
    baseline_usage: float = Field(default=100.0, ge=0)
    current_usage: float = Field(default=100.0, ge=0)
    plan_tier: Segment = Segment.SMB


# Response schemas
class LeadResponse(BaseModel):
    lead_id: str
    created_at: datetime
    name: str
    email: str
    company: Optional[str]
    segment: str
    persona: str
    source: str
    pricing_page_visits: int
    demo_requested: bool
    email_replies: int
    fit_score: int
    intent_score: int
    total_score: int
    score_reason: Optional[str]
    status: str
    next_best_action: Optional[str]
    
    class Config:
        from_attributes = True


class AccountResponse(BaseModel):
    account_id: str
    created_at: datetime
    account_name: str
    last_active_days: int
    tickets_last_7d: int
    payment_failed: bool
    baseline_usage: float
    current_usage: float
    plan_tier: str
    churn_risk: str
    churn_reason: Optional[str]
    recovery_actions: Optional[str]
    
    class Config:
        from_attributes = True


class AlertResponse(BaseModel):
    alert_id: str
    created_at: datetime
    alert_type: str
    entity_id: str
    entity_name: Optional[str]
    message: str
    
    class Config:
        from_attributes = True
