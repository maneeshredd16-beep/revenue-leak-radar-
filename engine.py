"""Scoring engine, churn detection, and business logic."""
import json
import random
from datetime import datetime, timedelta
from typing import Optional, List, Tuple
from sqlalchemy.orm import Session
from sqlalchemy import func

from models import Lead, LeadEvent, Account, AlertLog


# ══════════════════════════════════════════════════════════════════════════════
# CONFIGURATION
# ══════════════════════════════════════════════════════════════════════════════

class Config:
    """All configurable parameters in one place."""
    DATABASE_URL = "sqlite:///./revenue_leak_radar.db"
    HOT_LEAD_THRESHOLD = 70
    
    # Fit score weights
    SEGMENT_WEIGHTS = {"Enterprise": 40, "Mid": 25, "SMB": 15}
    PERSONA_WEIGHTS = {"Founder": 30, "RevOps": 25, "Sales": 20, "Marketing": 15}
    
    # Intent score weights
    EVENT_POINTS = {"demo_request": 25, "pricing_visit": 5, "email_reply": 10, "webinar_signup": 8}
    
    # Churn thresholds
    CHURN_INACTIVE_HIGH = 14
    CHURN_INACTIVE_MEDIUM = 8
    CHURN_USAGE_DROP = 0.6
    CHURN_TICKETS = 3
    
    # Revenue assumptions
    DEAL_VALUES = {"SMB": 5000, "Mid": 25000, "Enterprise": 100000}
    HOT_LEAD_SQL_RATE = 0.25
    CHURN_SAVE_RATE = 0.40


# ══════════════════════════════════════════════════════════════════════════════
# SCORING ENGINE
# ══════════════════════════════════════════════════════════════════════════════

def calculate_fit_score(segment: str, persona: str) -> Tuple[int, List[str]]:
    """
    Calculate fit score based on ICP alignment.
    
    Fit = "Is this the right type of buyer?"
    - Enterprise segment = highest value
    - Founder persona = decision maker
    """
    reasons = []
    score = 0
    
    seg_score = Config.SEGMENT_WEIGHTS.get(segment, 10)
    score += seg_score
    reasons.append(f"{segment} segment (+{seg_score})")
    
    per_score = Config.PERSONA_WEIGHTS.get(persona, 10)
    score += per_score
    reasons.append(f"{persona} persona (+{per_score})")
    
    return min(score, 70), reasons  # Cap at 70 to leave room for intent


def calculate_intent_score(lead: Lead, events: List[LeadEvent]) -> Tuple[int, List[str]]:
    """
    Calculate intent score from behavioral signals.
    
    Intent = "Are they showing buying signals?"
    - Demo requested = high intent
    - Pricing visits = interest
    - Email replies = engagement
    """
    reasons = []
    score = 0
    
    if lead.demo_requested:
        pts = Config.EVENT_POINTS["demo_request"]
        score += pts
        reasons.append(f"demo_requested (+{pts})")
    
    if lead.pricing_page_visits > 0:
        pts = lead.pricing_page_visits * Config.EVENT_POINTS["pricing_visit"]
        score += pts
        reasons.append(f"{lead.pricing_page_visits} pricing visits (+{pts})")
    
    if lead.email_replies > 0:
        pts = lead.email_replies * Config.EVENT_POINTS["email_reply"]
        score += pts
        reasons.append(f"{lead.email_replies} email replies (+{pts})")
    
    # Events (avoid double-counting demo_request)
    counted = set()
    for event in events:
        if event.event_type == "demo_request":
            continue
        if event.event_type not in counted:
            pts = Config.EVENT_POINTS.get(event.event_type, 5)
            score += pts
            reasons.append(f"{event.event_type} (+{pts})")
            counted.add(event.event_type)
    
    return min(score, 60), reasons  # Cap at 60


def generate_next_action(lead: Lead, status: str) -> str:
    """Rule-based next best action recommendation."""
    if status == "HOT":
        if lead.demo_requested:
            return f"Schedule demo call within 24h - {lead.persona} at {lead.segment} company"
        elif lead.pricing_page_visits >= 3:
            return "Send personalized demo invite - high pricing interest"
        else:
            return f"Direct outreach from AE - high-intent {lead.segment} lead"
    elif status == "WARM":
        if lead.pricing_page_visits > 0:
            return f"Send {lead.segment} case study + ROI calculator"
        else:
            return f"Add to {lead.segment} nurture sequence"
    else:
        return f"Add to {lead.segment} awareness campaign"


def score_lead(db: Session, lead: Lead) -> Lead:
    """Score a lead and update database record."""
    events = db.query(LeadEvent).filter(LeadEvent.lead_id == lead.lead_id).all()
    
    fit_score, fit_reasons = calculate_fit_score(lead.segment, lead.persona)
    intent_score, intent_reasons = calculate_intent_score(lead, events)
    
    total_score = min(100, fit_score + intent_score)
    
    if total_score >= Config.HOT_LEAD_THRESHOLD:
        status = "HOT"
    elif total_score >= 40:
        status = "WARM"
    else:
        status = "COLD"
    
    lead.fit_score = fit_score
    lead.intent_score = intent_score
    lead.total_score = total_score
    lead.score_reason = " + ".join(fit_reasons + intent_reasons)
    lead.status = status
    lead.next_best_action = generate_next_action(lead, status)
    
    db.commit()
    db.refresh(lead)
    return lead


# ══════════════════════════════════════════════════════════════════════════════
# CHURN DETECTION ENGINE
# ══════════════════════════════════════════════════════════════════════════════

def detect_churn_risk(account: Account) -> Tuple[str, str, List[str]]:
    """
    Analyze account for churn risk.
    
    HIGH = immediate intervention required
    MEDIUM = proactive outreach recommended
    LOW = monitor normally
    """
    indicators = []
    
    # Check signals
    if account.payment_failed:
        indicators.append("payment_failed")
    
    if account.last_active_days > Config.CHURN_INACTIVE_HIGH:
        indicators.append(f"inactive_{account.last_active_days}d")
    elif account.last_active_days >= Config.CHURN_INACTIVE_MEDIUM:
        indicators.append(f"low_activity_{account.last_active_days}d")
    
    if account.baseline_usage > 0:
        ratio = account.current_usage / account.baseline_usage
        if ratio < Config.CHURN_USAGE_DROP:
            drop = int((1 - ratio) * 100)
            indicators.append(f"usage_dropped_{drop}%")
    
    if account.tickets_last_7d >= Config.CHURN_TICKETS:
        indicators.append(f"high_tickets_{account.tickets_last_7d}")
    
    # Categorize risk
    risk = "LOW"
    for ind in indicators:
        if "payment_failed" in ind:
            risk = "HIGH"
            break
        if "inactive_" in ind:
            days = int(ind.split("_")[1].replace("d", ""))
            if days > Config.CHURN_INACTIVE_HIGH:
                risk = "HIGH"
                break
        if "usage_dropped" in ind:
            pct = int(ind.split("_")[2].replace("%", ""))
            if pct > 40:
                risk = "HIGH"
                break
    
    if risk != "HIGH" and (any("low_activity" in i or "high_tickets" in i for i in indicators) or len(indicators) >= 2):
        risk = "MEDIUM"
    
    reason = f"Risk signals: {', '.join(indicators)}" if indicators else "No risk signals"
    
    # Generate recovery actions for HIGH risk
    actions = []
    if risk == "HIGH":
        name = account.account_name
        tier = account.plan_tier
        
        if any("payment" in i for i in indicators):
            actions = [
                f"1. URGENT: Contact {name} about payment resolution",
                f"2. Offer payment plan options for {tier} tier",
                "3. Ensure no service disruption while resolving"
            ]
        else:
            actions = [
                f"1. CSM outreach to {name} within 48h",
                "2. Schedule value realization call",
                f"3. Share {tier} customer success stories"
            ]
    
    return risk, reason, actions


def assess_account(db: Session, account: Account) -> Account:
    """Assess churn risk and update database."""
    risk, reason, actions = detect_churn_risk(account)
    
    account.churn_risk = risk
    account.churn_reason = reason
    account.recovery_actions = json.dumps(actions) if actions else None
    
    db.commit()
    db.refresh(account)
    return account


# ══════════════════════════════════════════════════════════════════════════════
# ALERT SYSTEM
# ══════════════════════════════════════════════════════════════════════════════

def create_hot_lead_alert(db: Session, lead: Lead) -> Optional[AlertLog]:
    """Create alert for hot lead (if not already exists)."""
    if lead.status != "HOT":
        return None
    
    existing = db.query(AlertLog).filter(
        AlertLog.entity_id == lead.lead_id,
        AlertLog.alert_type == "hot_lead"
    ).first()
    
    if existing:
        return None
    
    message = f"""🔥 HOT LEAD: {lead.name} ({lead.email})
Company: {lead.company or 'Unknown'}
Score: {lead.total_score}/100 | Segment: {lead.segment} | Persona: {lead.persona}
Reason: {lead.score_reason}
Action: {lead.next_best_action}"""
    
    alert = AlertLog(
        alert_type="hot_lead",
        entity_id=lead.lead_id,
        entity_name=lead.name,
        message=message
    )
    db.add(alert)
    db.commit()
    return alert


def create_churn_alert(db: Session, account: Account) -> Optional[AlertLog]:
    """Create alert for high churn risk (if not already exists)."""
    if account.churn_risk != "HIGH":
        return None
    
    existing = db.query(AlertLog).filter(
        AlertLog.entity_id == account.account_id,
        AlertLog.alert_type == "churn_risk"
    ).first()
    
    if existing:
        return None
    
    actions = ""
    if account.recovery_actions:
        actions = "\n".join(json.loads(account.recovery_actions))
    
    message = f"""⚠️ CHURN RISK: {account.account_name}
Risk: {account.churn_risk} | Plan: {account.plan_tier}
Reason: {account.churn_reason}
Recovery Actions:
{actions}"""
    
    alert = AlertLog(
        alert_type="churn_risk",
        entity_id=account.account_id,
        entity_name=account.account_name,
        message=message
    )
    db.add(alert)
    db.commit()
    return alert


# ══════════════════════════════════════════════════════════════════════════════
# REPORTING ENGINE
# ══════════════════════════════════════════════════════════════════════════════

def calculate_metrics(db: Session) -> dict:
    """Calculate weekly metrics with revenue impact estimation."""
    total_leads = db.query(Lead).count()
    hot_leads = db.query(Lead).filter(Lead.status == "HOT").all()
    hot_count = len(hot_leads)
    
    high_churn = db.query(Account).filter(Account.churn_risk == "HIGH").count()
    
    alerts_by_type = dict(
        db.query(AlertLog.alert_type, func.count(AlertLog.alert_id))
        .group_by(AlertLog.alert_type)
        .all()
    )
    
    # Revenue estimation
    hot_revenue = sum(
        Config.DEAL_VALUES.get(l.segment, 5000) * Config.HOT_LEAD_SQL_RATE
        for l in hot_leads
    )
    
    high_risk = db.query(Account).filter(Account.churn_risk == "HIGH").all()
    churn_save = sum(
        Config.DEAL_VALUES.get(a.plan_tier, 5000) * Config.CHURN_SAVE_RATE
        for a in high_risk
    )
    
    return {
        "total_leads": total_leads,
        "hot_leads_count": hot_count,
        "churn_flags_count": high_churn,
        "alerts_by_type": alerts_by_type,
        "estimated_hot_lead_revenue": round(hot_revenue, 2),
        "estimated_churn_save": round(churn_save, 2),
        "total_impact": round(hot_revenue + churn_save, 2)
    }


def generate_executive_summary(metrics: dict) -> str:
    """Generate CEO-friendly summary."""
    return f"""
════════════════════════════════════════════════════════════
          REVENUE LEAK RADAR — WEEKLY SUMMARY
          Generated: {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}
════════════════════════════════════════════════════════════

📊 KEY METRICS
   • Total leads in system: {metrics['total_leads']}
   • Hot leads (score ≥70): {metrics['hot_leads_count']}
   • Churn risk flags (HIGH): {metrics['churn_flags_count']}

💰 ESTIMATED REVENUE IMPACT
   • Pipeline from hot leads: ${metrics['estimated_hot_lead_revenue']:,.0f}
   • Revenue protected from churn: ${metrics['estimated_churn_save']:,.0f}
   • TOTAL ESTIMATED IMPACT: ${metrics['total_impact']:,.0f}

🎯 RECOMMENDED ACTIONS
   1. Sales: Prioritize {metrics['hot_leads_count']} hot leads within 24h
   2. CS: Execute recovery for {metrics['churn_flags_count']} HIGH-risk accounts
   3. Ops: Review alert response times

════════════════════════════════════════════════════════════
Note: Estimates use configurable assumptions (SQL rate: {Config.HOT_LEAD_SQL_RATE*100:.0f}%, 
Save rate: {Config.CHURN_SAVE_RATE*100:.0f}%). Calibrate with historical data.
════════════════════════════════════════════════════════════
"""


# ══════════════════════════════════════════════════════════════════════════════
# DATA INTEGRITY CHECKS
# ══════════════════════════════════════════════════════════════════════════════

def check_integrity(db: Session) -> dict:
    """Run data quality checks to prevent metric inflation."""
    issues = []
    
    # Duplicate emails
    dupes = (
        db.query(Lead.email, func.count(Lead.lead_id))
        .group_by(Lead.email)
        .having(func.count(Lead.lead_id) > 1)
        .all()
    )
    if dupes:
        issues.append({
            "type": "duplicate_email",
            "severity": "HIGH",
            "description": f"{len(dupes)} email(s) with multiple records",
            "affected": [e for e, _ in dupes]
        })
    
    # Event inflation (>10 events per lead)
    inflated = (
        db.query(LeadEvent.lead_id, func.count(LeadEvent.event_id))
        .group_by(LeadEvent.lead_id)
        .having(func.count(LeadEvent.event_id) > 10)
        .all()
    )
    if inflated:
        issues.append({
            "type": "event_inflation",
            "severity": "MEDIUM",
            "description": f"{len(inflated)} lead(s) with >10 events",
            "affected": [lid for lid, _ in inflated]
        })
    
    # Invalid scores
    invalid = db.query(Lead).filter(Lead.total_score > 100).all()
    if invalid:
        issues.append({
            "type": "invalid_score",
            "severity": "HIGH",
            "description": f"{len(invalid)} lead(s) with score > 100",
            "affected": [l.email for l in invalid]
        })
    
    return {
        "checked_at": datetime.utcnow().isoformat(),
        "total_leads": db.query(Lead).count(),
        "total_events": db.query(LeadEvent).count(),
        "total_accounts": db.query(Account).count(),
        "issues": issues,
        "is_clean": len(issues) == 0
    }


# ══════════════════════════════════════════════════════════════════════════════
# SEED DATA GENERATOR
# ══════════════════════════════════════════════════════════════════════════════

FIRST_NAMES = ["Sarah", "Michael", "Emily", "David", "Jessica", "James", "Ashley", 
               "John", "Amanda", "Robert", "Stephanie", "William", "Jennifer", 
               "Christopher", "Nicole", "Daniel", "Samantha", "Matthew", "Rachel",
               "Andrew", "Lauren", "Joseph", "Megan", "Anthony", "Elizabeth"]

LAST_NAMES = ["Johnson", "Smith", "Williams", "Brown", "Jones", "Garcia", "Miller",
              "Davis", "Rodriguez", "Martinez", "Wilson", "Anderson", "Taylor",
              "Thomas", "Moore", "Jackson", "Martin", "Lee", "Thompson", "White"]

COMPANIES = ["TechFlow", "DataDriven", "CloudScale", "RevenuePro", "GrowthLabs",
             "SalesPlus", "MarketMaster", "InsightIQ", "PipelinePro", "LeadGenius"]


def seed_database(db: Session):
    """Generate realistic demo data."""
    if db.query(Lead).count() > 0:
        return {"status": "skipped", "reason": "Database already has data"}
    
    leads = []
    
    # Guaranteed hot leads (5)
    hot_profiles = [
        {"seg": "Enterprise", "per": "Founder", "demo": True, "pricing": 5, "replies": 2},
        {"seg": "Enterprise", "per": "RevOps", "demo": True, "pricing": 4, "replies": 1},
        {"seg": "Mid", "per": "Founder", "demo": True, "pricing": 6, "replies": 2},
        {"seg": "Enterprise", "per": "Sales", "demo": True, "pricing": 3, "replies": 3},
        {"seg": "Mid", "per": "RevOps", "demo": True, "pricing": 5, "replies": 2},
    ]
    
    for i, p in enumerate(hot_profiles):
        lead = Lead(
            name=f"{FIRST_NAMES[i]} {LAST_NAMES[i]}",
            email=f"{FIRST_NAMES[i].lower()}.{LAST_NAMES[i].lower()}@{COMPANIES[i].lower()}.com",
            company=COMPANIES[i],
            segment=p["seg"],
            persona=p["per"],
            source=random.choice(["inbound", "referral"]),
            demo_requested=p["demo"],
            pricing_page_visits=p["pricing"],
            email_replies=p["replies"]
        )
        leads.append(lead)
    
    # Additional random leads (20)
    for i in range(5, 25):
        lead = Lead(
            name=f"{FIRST_NAMES[i % len(FIRST_NAMES)]} {LAST_NAMES[i % len(LAST_NAMES)]}",
            email=f"lead{i}@{COMPANIES[i % len(COMPANIES)].lower()}.com",
            company=COMPANIES[i % len(COMPANIES)],
            segment=random.choice(["SMB", "SMB", "SMB", "Mid", "Mid", "Enterprise"]),
            persona=random.choice(["Sales", "Sales", "Marketing", "RevOps", "Founder"]),
            source=random.choice(["inbound", "outbound", "referral", "partner"]),
            demo_requested=random.random() < 0.3,
            pricing_page_visits=random.randint(0, 4),
            email_replies=random.randint(0, 2)
        )
        leads.append(lead)
    
    for lead in leads:
        db.add(lead)
    db.commit()
    
    # Score leads and create alerts
    for lead in leads:
        db.refresh(lead)
        score_lead(db, lead)
        create_hot_lead_alert(db, lead)
    
    # Generate events (40)
    event_types = ["pricing_visit", "demo_request", "webinar_signup", "email_reply"]
    for i in range(40):
        lead = leads[i % 5] if i < 15 else random.choice(leads)
        event = LeadEvent(
            lead_id=lead.lead_id,
            event_type=random.choice(event_types),
            event_time=datetime.utcnow() - timedelta(days=random.randint(0, 14)),
            intent_points=random.randint(5, 25)
        )
        db.add(event)
    db.commit()
    
    # Rescore leads with events
    for lead in leads[:10]:
        score_lead(db, lead)
        create_hot_lead_alert(db, lead)
    
    # Generate accounts (10) with guaranteed high risk (3)
    high_risk_profiles = [
        {"name": "Acme Corp", "tier": "Enterprise", "inactive": 21, "usage": 0.3, "tickets": 5, "payment": True},
        {"name": "TechStart", "tier": "Mid", "inactive": 18, "usage": 0.4, "tickets": 2, "payment": False},
        {"name": "DataFlow", "tier": "SMB", "inactive": 16, "usage": 0.5, "tickets": 4, "payment": False},
    ]
    
    for p in high_risk_profiles:
        baseline = random.uniform(80, 120)
        account = Account(
            account_name=p["name"],
            plan_tier=p["tier"],
            last_active_days=p["inactive"],
            baseline_usage=baseline,
            current_usage=baseline * p["usage"],
            tickets_last_7d=p["tickets"],
            payment_failed=p["payment"]
        )
        db.add(account)
        db.commit()
        db.refresh(account)
        assess_account(db, account)
        create_churn_alert(db, account)
    
    # Additional random accounts
    for name in ["GlobalTech", "InnovateCo", "ScaleRight", "GrowthEngine", "DataPro", "CloudFirst", "AgileOps"]:
        baseline = random.uniform(70, 130)
        account = Account(
            account_name=name,
            plan_tier=random.choice(["SMB", "Mid", "Enterprise"]),
            last_active_days=random.randint(0, 12),
            baseline_usage=baseline,
            current_usage=baseline * random.uniform(0.7, 1.2),
            tickets_last_7d=random.randint(0, 2),
            payment_failed=random.random() < 0.05
        )
        db.add(account)
        db.commit()
        db.refresh(account)
        assess_account(db, account)
        create_churn_alert(db, account)
    
    hot = db.query(Lead).filter(Lead.status == "HOT").count()
    high = db.query(Account).filter(Account.churn_risk == "HIGH").count()
    
    return {
        "status": "completed",
        "leads_created": 25,
        "events_created": 40,
        "accounts_created": 10,
        "hot_leads": hot,
        "high_risk_accounts": high
    }
