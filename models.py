"""SQLAlchemy database models and setup."""
import uuid
from datetime import datetime
from sqlalchemy import create_engine, Column, String, Integer, Float, Boolean, DateTime, Text, ForeignKey, func
from sqlalchemy.orm import sessionmaker, declarative_base, relationship, Session


def generate_uuid():
    return str(uuid.uuid4())


# Database setup
Base = declarative_base()


def get_database_url():
    """Get database URL from config."""
    return "sqlite:///./revenue_leak_radar.db"


engine = create_engine(get_database_url(), connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db():
    """FastAPI dependency for database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class Lead(Base):
    """Lead record with scoring fields."""
    __tablename__ = "leads"
    
    lead_id = Column(String(36), primary_key=True, default=generate_uuid)
    created_at = Column(DateTime, default=datetime.utcnow)
    name = Column(String(255), nullable=False)
    email = Column(String(255), unique=True, nullable=False, index=True)
    company = Column(String(255))
    segment = Column(String(20), nullable=False)      # SMB, Mid, Enterprise
    persona = Column(String(20), nullable=False)      # Founder, RevOps, Sales, Marketing
    source = Column(String(20), nullable=False)       # inbound, outbound, referral, partner
    pricing_page_visits = Column(Integer, default=0)
    demo_requested = Column(Boolean, default=False)
    email_replies = Column(Integer, default=0)
    notes = Column(Text)
    
    # Computed scores
    fit_score = Column(Integer, default=0)
    intent_score = Column(Integer, default=0)
    total_score = Column(Integer, default=0)
    score_reason = Column(Text)
    status = Column(String(20), default="WARM")       # COLD, WARM, HOT
    next_best_action = Column(Text)
    
    events = relationship("LeadEvent", back_populates="lead", cascade="all, delete-orphan")


class LeadEvent(Base):
    """Intent signals tied to leads."""
    __tablename__ = "lead_events"
    
    event_id = Column(String(36), primary_key=True, default=generate_uuid)
    lead_id = Column(String(36), ForeignKey("leads.lead_id"), nullable=False, index=True)
    event_time = Column(DateTime, default=datetime.utcnow)
    event_type = Column(String(30), nullable=False)   # pricing_visit, demo_request, etc.
    intent_points = Column(Integer, default=0)
    
    lead = relationship("Lead", back_populates="events")


class Account(Base):
    """Customer account for churn detection."""
    __tablename__ = "accounts"
    
    account_id = Column(String(36), primary_key=True, default=generate_uuid)
    created_at = Column(DateTime, default=datetime.utcnow)
    account_name = Column(String(255), nullable=False)
    last_active_days = Column(Integer, default=0)
    tickets_last_7d = Column(Integer, default=0)
    payment_failed = Column(Boolean, default=False)
    baseline_usage = Column(Float, default=100.0)
    current_usage = Column(Float, default=100.0)
    plan_tier = Column(String(20), default="SMB")
    
    # Computed risk
    churn_risk = Column(String(10), default="LOW")    # LOW, MEDIUM, HIGH
    churn_reason = Column(Text)
    recovery_actions = Column(Text)                   # JSON list


class AlertLog(Base):
    """System-generated alerts."""
    __tablename__ = "alerts_log"
    
    alert_id = Column(String(36), primary_key=True, default=generate_uuid)
    created_at = Column(DateTime, default=datetime.utcnow)
    alert_type = Column(String(20), nullable=False)   # hot_lead, churn_risk
    entity_id = Column(String(36), nullable=False)
    entity_name = Column(String(255))
    message = Column(Text, nullable=False)
    slack_sent = Column(Boolean, default=False)
