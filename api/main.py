"""
VelocityLoop API
----------------
FastAPI backend exposing the LangGraph pipeline and data endpoints
consumed by the Streamlit dashboard.
"""

from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional
import structlog
import uuid

from agents.orchestrator import run_pipeline, resume_pipeline
from agents.eval_agent import eval_agent

logger = structlog.get_logger()

app = FastAPI(
    title="VelocityLoop API",
    description="Multi-agent system for closing the gap between individual AI speed and team delivery velocity",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── In-memory store for demo mode ──────────────────────────────────────────
# In production: replace with Postgres queries via SQLAlchemy
pipeline_runs: dict = {}
metrics_store: dict = {}


# ── Request / Response models ───────────────────────────────────────────────

class AnalyzePRRequest(BaseModel):
    org_id: str
    repo: str
    pr_number: int
    thread_id: Optional[str] = None


class GateDecisionRequest(BaseModel):
    human_decision: str        # 'approved' | 'blocked'
    decided_by: str
    notes: Optional[str] = None


class MetricsRequest(BaseModel):
    org_id: str
    days: int = 30


# ── Health ──────────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    return {"status": "ok", "service": "velocityloop-api"}


# ── Pipeline endpoints ───────────────────────────────────────────────────────

@app.post("/analyze/pr")
async def analyze_pr(request: AnalyzePRRequest, background_tasks: BackgroundTasks):
    """
    Kicks off the VelocityLoop pipeline for a specific PR.
    Returns immediately with a thread_id for polling.
    Pipeline runs async in background.
    """
    thread_id = request.thread_id or str(uuid.uuid4())

    pipeline_runs[thread_id] = {"status": "running", "thread_id": thread_id}

    async def run():
        result = await run_pipeline(
            org_id=request.org_id,
            repo=request.repo,
            pr_number=request.pr_number,
            thread_id=thread_id,
        )
        pipeline_runs[thread_id] = {
            "status": "paused_for_human" if result["paused_for_human"] else
                      "error" if result["error"] else "complete",
            **result,
        }

    background_tasks.add_task(run)

    return {"thread_id": thread_id, "status": "started"}


@app.get("/analyze/pr/{thread_id}")
async def get_pipeline_status(thread_id: str):
    """Poll pipeline status by thread_id"""
    result = pipeline_runs.get(thread_id)
    if not result:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    return result


@app.post("/gate/{thread_id}/decide")
async def gate_decision(thread_id: str, request: GateDecisionRequest):
    """
    Human approval gate decision.
    Resumes a paused pipeline after a human reviews and decides.
    """
    if request.human_decision not in ("approved", "blocked"):
        raise HTTPException(status_code=400, detail="Decision must be 'approved' or 'blocked'")

    run = pipeline_runs.get(thread_id)
    if not run:
        raise HTTPException(status_code=404, detail="Pipeline not found")

    if run.get("status") != "paused_for_human":
        raise HTTPException(status_code=400, detail="Pipeline is not awaiting a decision")

    result = await resume_pipeline(
        thread_id=thread_id,
        human_decision=request.human_decision,
        decided_by=request.decided_by,
    )

    pipeline_runs[thread_id] = {
        "status": "complete" if result.get("complete") else "error",
        **result,
    }

    return result


# ── Metrics endpoints ────────────────────────────────────────────────────────

@app.post("/metrics/snapshot")
async def get_metrics_snapshot(request: MetricsRequest):
    """
    Returns current velocity metrics for an org.
    In demo mode: returns computed mock data.
    In production: queries Postgres velocity_snapshots table.
    """
    from datetime import datetime, timedelta
    import random

    # Demo mode: generate realistic mock metrics
    # Replace with DB query in production
    days = request.days
    snapshots = []

    for i in range(min(days // 7, 8)):  # Weekly snapshots
        date = (datetime.utcnow() - timedelta(weeks=i)).date().isoformat()
        total_prs = random.randint(45, 85)
        ai_prs = int(total_prs * random.uniform(0.35, 0.65))

        snapshot = {
            "snapshot_date": date,
            "total_prs_opened": total_prs,
            "ai_prs_opened": ai_prs,
            "human_prs_opened": total_prs - ai_prs,
            "avg_pr_size_lines": random.uniform(280, 620),
            "total_prs_merged": int(total_prs * random.uniform(0.55, 0.80)),
            "avg_time_to_first_review_hrs": random.uniform(8, 38),
            "avg_time_to_merge_hrs": random.uniform(24, 96),
            "avg_review_cycles": random.uniform(1.4, 3.2),
            "velocity_gap_score": random.uniform(0.25, 0.72),
            "bottleneck": random.choice([
                "review_queue", "review_churn", "pr_size", "review_queue"  # weighted
            ]),
        }
        snapshots.append(snapshot)

    return {"org_id": request.org_id, "snapshots": snapshots}


@app.get("/metrics/bottleneck/{org_id}")
async def get_bottleneck_breakdown(org_id: str):
    """
    Returns bottleneck breakdown for the heatmap view.
    Shows where AI-generated code is getting stuck.
    """
    import random

    # Demo data — replace with DB query
    repos = ["api-service", "frontend", "data-pipeline", "auth-service", "infra"]
    breakdown = []

    for repo in repos:
        total_prs = random.randint(10, 40)
        ai_prs = int(total_prs * random.uniform(0.3, 0.7))
        breakdown.append({
            "repo": repo,
            "total_prs": total_prs,
            "ai_prs": ai_prs,
            "avg_review_hrs": random.uniform(6, 48),
            "avg_review_cycles": random.uniform(1.2, 3.5),
            "velocity_gap": random.uniform(0.2, 0.8),
            "primary_bottleneck": random.choice(["review_queue", "review_churn", "pr_size"]),
        })

    return {"org_id": org_id, "repos": breakdown}


# ── Leadership Brief ─────────────────────────────────────────────────────────

@app.post("/brief/generate")
async def generate_brief(request: MetricsRequest):
    """
    Triggers the Eval Agent to generate a weekly leadership brief.
    """
    # Get metrics history
    metrics_response = await get_metrics_snapshot(request)
    snapshots = metrics_response["snapshots"]

    if not snapshots:
        raise HTTPException(status_code=400, detail="No metrics data available")

    brief = await eval_agent(
        org_id=request.org_id,
        metrics_history=snapshots,
    )

    return brief


@app.get("/brief/latest/{org_id}")
async def get_latest_brief(org_id: str):
    """Returns the most recent leadership brief for an org"""
    # Demo mode: generate on demand
    from api.main import generate_brief
    return await generate_brief(MetricsRequest(org_id=org_id))
