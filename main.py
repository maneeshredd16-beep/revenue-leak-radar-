"""
REVENUE LEAK RADAR — GTM Revenue Recovery System
Single-file prototype for RevOps/GTM Ops demonstrations

Run:
    pip install fastapi uvicorn sqlalchemy pydantic pydantic-settings
    python main.py

Then open: http://localhost:8000/docs

Features:
- Lead intake with fit/intent scoring
- Churn risk detection with recovery playbooks
- Revenue leakage analytics
- Weekly executive reporting
- Data integrity checks
"""
from contextlib import asynccontextmanager
from typing import Optional
from fastapi import FastAPI, HTTPException, Query, Depends
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import func

from models import Base, engine, get_db, Lead, LeadEvent, Account, AlertLog
from schemas import (
    LeadCreate, EventCreate, AccountCreate,
    LeadResponse, AccountResponse, AlertResponse
)
from engine import (
    Config, score_lead, assess_account,
    create_hot_lead_alert, create_churn_alert,
    calculate_metrics, generate_executive_summary,
    check_integrity, seed_database
)


# ══════════════════════════════════════════════════════════════════════════════
# FASTAPI APPLICATION
# ══════════════════════════════════════════════════════════════════════════════

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize database on startup."""
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="Revenue Leak Radar",
    description="""
## GTM Revenue Recovery System

Prevents revenue leakage at two critical points:
1. **Acquisition** - Lead scoring identifies hot leads for immediate action
2. **Retention** - Churn detection flags at-risk accounts

### Modules
- **Lead Scoring**: Fit + Intent = Explainable scores with next-best-action
- **Churn Detection**: Payment/Activity/Usage signals → Recovery playbooks
- **Reporting**: Weekly metrics with revenue impact estimation
- **Integrity**: Data quality checks prevent metric inflation
    """,
    version="1.0.0",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─── Root ─────────────────────────────────────────────────────────────────────

@app.get("/", tags=["system"])
def root():
    """System info and endpoint overview."""
    return {
        "name": "Revenue Leak Radar",
        "version": "1.0.0",
        "status": "operational",
        "endpoints": {
            "leads": "/leads",
            "hot_leads": "/leads/hot",
            "accounts": "/accounts",
            "at_risk": "/accounts/risk",
            "report": "/report/weekly",
            "integrity": "/integrity/check",
            "seed": "/seed",
            "docs": "/docs"
        },
        "config": {
            "hot_threshold": Config.HOT_LEAD_THRESHOLD,
            "deal_values": Config.DEAL_VALUES
        }
    }


@app.get("/health", tags=["system"])
def health():
    return {"status": "healthy"}


@app.post("/seed", tags=["system"])
def seed(db: Session = Depends(get_db)):
    """Populate database with demo data."""
    return seed_database(db)


# ─── Leads ────────────────────────────────────────────────────────────────────

@app.post("/leads", response_model=LeadResponse, status_code=201, tags=["leads"])
def create_lead(data: LeadCreate, db: Session = Depends(get_db)):
    """Create lead with automatic scoring."""
    if db.query(Lead).filter(Lead.email == data.email).first():
        raise HTTPException(400, f"Lead with email {data.email} already exists")
    
    lead = Lead(
        name=data.name,
        email=data.email,
        company=data.company,
        segment=data.segment.value,
        persona=data.persona.value,
        source=data.source.value,
        pricing_page_visits=data.pricing_page_visits,
        demo_requested=data.demo_requested,
        email_replies=data.email_replies,
        notes=data.notes
    )
    db.add(lead)
    db.commit()
    db.refresh(lead)
    
    lead = score_lead(db, lead)
    create_hot_lead_alert(db, lead)
    
    return lead


@app.get("/leads", tags=["leads"])
def list_leads(
    db: Session = Depends(get_db),
    skip: int = 0,
    limit: int = 50,
    segment: Optional[str] = None,
    status: Optional[str] = None
):
    """List leads with optional filtering."""
    query = db.query(Lead)
    if segment:
        query = query.filter(Lead.segment == segment)
    if status:
        query = query.filter(Lead.status == status)
    
    leads = query.order_by(Lead.total_score.desc()).offset(skip).limit(limit).all()
    return {"leads": leads, "count": query.count()}


@app.get("/leads/hot", tags=["leads"])
def get_hot_leads(db: Session = Depends(get_db), limit: int = 20):
    """Get HOT leads ready for sales engagement."""
    leads = (
        db.query(Lead)
        .filter(Lead.status == "HOT")
        .order_by(Lead.total_score.desc())
        .limit(limit)
        .all()
    )
    return {"leads": leads, "count": len(leads)}


@app.get("/leads/{lead_id}", response_model=LeadResponse, tags=["leads"])
def get_lead(lead_id: str, db: Session = Depends(get_db)):
    """Get specific lead."""
    lead = db.query(Lead).filter(Lead.lead_id == lead_id).first()
    if not lead:
        raise HTTPException(404, "Lead not found")
    return lead


@app.delete("/leads/{lead_id}", status_code=204, tags=["leads"])
def delete_lead(lead_id: str, db: Session = Depends(get_db)):
    """Delete lead."""
    lead = db.query(Lead).filter(Lead.lead_id == lead_id).first()
    if not lead:
        raise HTTPException(404, "Lead not found")
    db.delete(lead)
    db.commit()


# ─── Events ───────────────────────────────────────────────────────────────────

@app.post("/leads/events", status_code=201, tags=["leads"])
def create_event(data: EventCreate, db: Session = Depends(get_db)):
    """Record lead event and rescore."""
    lead = db.query(Lead).filter(Lead.lead_id == data.lead_id).first()
    if not lead:
        raise HTTPException(404, f"Lead {data.lead_id} not found")
    
    event = LeadEvent(
        lead_id=data.lead_id,
        event_type=data.event_type.value,
        intent_points=Config.EVENT_POINTS.get(data.event_type.value, 5)
    )
    db.add(event)
    
    # Update lead attributes
    if data.event_type.value == "demo_request":
        lead.demo_requested = True
    elif data.event_type.value == "pricing_visit":
        lead.pricing_page_visits = min(10, lead.pricing_page_visits + 1)
    elif data.event_type.value == "email_reply":
        lead.email_replies = min(5, lead.email_replies + 1)
    
    db.commit()
    db.refresh(event)
    
    # Rescore
    lead = score_lead(db, lead)
    create_hot_lead_alert(db, lead)
    
    return {"event_id": event.event_id, "lead_score": lead.total_score, "lead_status": lead.status}


# ─── Accounts ─────────────────────────────────────────────────────────────────

@app.post("/accounts", response_model=AccountResponse, status_code=201, tags=["accounts"])
def create_account(data: AccountCreate, db: Session = Depends(get_db)):
    """Create account with churn risk assessment."""
    account = Account(
        account_name=data.account_name,
        last_active_days=data.last_active_days,
        tickets_last_7d=data.tickets_last_7d,
        payment_failed=data.payment_failed,
        baseline_usage=data.baseline_usage,
        current_usage=data.current_usage,
        plan_tier=data.plan_tier.value
    )
    db.add(account)
    db.commit()
    db.refresh(account)
    
    account = assess_account(db, account)
    create_churn_alert(db, account)
    
    return account


@app.get("/accounts", tags=["accounts"])
def list_accounts(
    db: Session = Depends(get_db),
    skip: int = 0,
    limit: int = 50,
    churn_risk: Optional[str] = None
):
    """List accounts with optional filtering."""
    query = db.query(Account)
    if churn_risk:
        query = query.filter(Account.churn_risk == churn_risk)
    
    accounts = (
        query
        .order_by(Account.churn_risk.desc(), Account.last_active_days.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )
    return {"accounts": accounts, "count": query.count()}


@app.get("/accounts/risk", tags=["accounts"])
def get_at_risk_accounts(db: Session = Depends(get_db), limit: int = 20):
    """Get accounts at risk of churning."""
    accounts = (
        db.query(Account)
        .filter(Account.churn_risk.in_(["HIGH", "MEDIUM"]))
        .order_by(Account.churn_risk.desc())
        .limit(limit)
        .all()
    )
    return {"accounts": accounts, "count": len(accounts)}


@app.get("/accounts/{account_id}", response_model=AccountResponse, tags=["accounts"])
def get_account(account_id: str, db: Session = Depends(get_db)):
    """Get specific account."""
    account = db.query(Account).filter(Account.account_id == account_id).first()
    if not account:
        raise HTTPException(404, "Account not found")
    return account


# ─── Reports ──────────────────────────────────────────────────────────────────

@app.get("/report/weekly", tags=["reports"])
def weekly_report(db: Session = Depends(get_db)):
    """Generate weekly executive report."""
    metrics = calculate_metrics(db)
    summary = generate_executive_summary(metrics)
    return {"metrics": metrics, "executive_summary": summary}


@app.get("/report/metrics", tags=["reports"])
def raw_metrics(db: Session = Depends(get_db)):
    """Get raw metrics for dashboards."""
    return calculate_metrics(db)


@app.get("/report/dashboard", tags=["reports"])
def dashboard_data(db: Session = Depends(get_db)):
    """Get all data for dashboard in one call."""
    hot_leads = (
        db.query(Lead)
        .filter(Lead.status == "HOT")
        .order_by(Lead.total_score.desc())
        .limit(10)
        .all()
    )
    
    at_risk = (
        db.query(Account)
        .filter(Account.churn_risk.in_(["HIGH", "MEDIUM"]))
        .order_by(Account.churn_risk.desc())
        .limit(10)
        .all()
    )
    
    alerts = (
        db.query(AlertLog)
        .order_by(AlertLog.created_at.desc())
        .limit(20)
        .all()
    )
    
    return {
        "hot_leads": [
            {"name": l.name, "email": l.email, "company": l.company, 
             "segment": l.segment, "score": l.total_score, "action": l.next_best_action}
            for l in hot_leads
        ],
        "at_risk_accounts": [
            {"name": a.account_name, "tier": a.plan_tier, "risk": a.churn_risk,
             "reason": a.churn_reason, "inactive_days": a.last_active_days}
            for a in at_risk
        ],
        "recent_alerts": [
            {"type": a.alert_type, "entity": a.entity_name, 
             "message": a.message[:100], "time": a.created_at.isoformat()}
            for a in alerts
        ],
        "metrics": calculate_metrics(db)
    }


# ─── Integrity ────────────────────────────────────────────────────────────────

@app.get("/integrity/check", tags=["integrity"])
def integrity_check(db: Session = Depends(get_db)):
    """Run data quality checks."""
    return check_integrity(db)


@app.get("/integrity/stats", tags=["integrity"])
def data_stats(db: Session = Depends(get_db)):
    """Get database stats using COUNT DISTINCT."""
    return {
        "leads": db.query(func.count(func.distinct(Lead.lead_id))).scalar(),
        "unique_emails": db.query(func.count(func.distinct(Lead.email))).scalar(),
        "events": db.query(func.count(func.distinct(LeadEvent.event_id))).scalar(),
        "accounts": db.query(func.count(func.distinct(Account.account_id))).scalar(),
        "leads_by_status": dict(
            db.query(Lead.status, func.count(Lead.lead_id))
            .group_by(Lead.status)
            .all()
        ),
        "accounts_by_risk": dict(
            db.query(Account.churn_risk, func.count(Account.account_id))
            .group_by(Account.churn_risk)
            .all()
        ),
        "note": "All counts use COUNT DISTINCT to prevent inflation"
    }


# ─── Alerts ───────────────────────────────────────────────────────────────────

@app.get("/alerts", tags=["alerts"])
def list_alerts(db: Session = Depends(get_db), limit: int = 50):
    """Get recent alerts."""
    alerts = (
        db.query(AlertLog)
        .order_by(AlertLog.created_at.desc())
        .limit(limit)
        .all()
    )
    return {"alerts": alerts, "count": len(alerts)}


# ══════════════════════════════════════════════════════════════════════════════
# MAIN ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import uvicorn
    
    print("""
╔══════════════════════════════════════════════════════════════════╗
║               REVENUE LEAK RADAR                                  ║
║               GTM Revenue Recovery System                         ║
╠══════════════════════════════════════════════════════════════════╣
║  Starting server...                                               ║
║                                                                   ║
║  API Docs:  http://localhost:8000/docs                           ║
║  Seed Data: POST http://localhost:8000/seed                      ║
║                                                                   ║
║  Quick Start:                                                     ║
║  1. Open http://localhost:8000/docs                              ║
║  2. Call POST /seed to generate demo data                        ║
║  3. Explore /leads/hot, /accounts/risk, /report/weekly           ║
╚══════════════════════════════════════════════════════════════════╝
    """)
    
    uvicorn.run(app, host="0.0.0.0", port=8000)
