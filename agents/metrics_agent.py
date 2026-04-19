"""
Metrics Agent
-------------
The data engine behind VelocityLoop.

Computes the velocity gap: the ratio between how fast individuals
are generating code (individual velocity) vs how fast the team
is actually shipping (team velocity).

This is the number that matters. Everything else is context for it.
"""

import structlog
from datetime import datetime, timedelta
from sqlalchemy import text
from agents.state import VelocityLoopState, MetricsResult

logger = structlog.get_logger()


def calculate_velocity_gap(
    avg_pr_size: float,
    ai_pr_ratio: float,
    avg_time_to_review_hrs: float,
    avg_review_cycles: float,
) -> float:
    """
    Velocity gap score: 0.0 = no gap (individual = team speed)
                        1.0 = maximum gap (individual fast, team stuck)

    Formula weights the factors that research shows matter most:
    - Review time is the #1 bottleneck in AI-heavy teams
    - Review cycles compound: each cycle = context switch cost
    - PR size amplifies both
    """
    # Normalize each factor to 0-1
    review_time_score = min(avg_time_to_review_hrs / 48.0, 1.0)     # >48hrs = maxed out
    review_cycles_score = min((avg_review_cycles - 1) / 4.0, 1.0)   # >5 cycles = maxed
    pr_size_score = min(avg_pr_size / 800.0, 1.0)                    # >800 lines = maxed

    # AI ratio amplifies the gap — more AI PRs = more pressure on review
    ai_amplifier = 1.0 + (ai_pr_ratio * 0.5)

    raw_score = (
        (review_time_score * 0.45) +
        (review_cycles_score * 0.35) +
        (pr_size_score * 0.20)
    ) * ai_amplifier

    return round(min(raw_score, 1.0), 3)


def identify_bottleneck(
    avg_time_to_review_hrs: float,
    avg_review_cycles: float,
    avg_pr_size: float,
    gate_trigger_rate: float,
) -> str:
    """
    Identifies the primary bottleneck in the delivery pipeline.
    One clear answer — not a list — so leaders know where to focus.
    """
    scores = {
        "review_queue": avg_time_to_review_hrs / 24.0,          # Days to first review
        "review_churn": avg_review_cycles / 3.0,                 # Cycles above baseline
        "pr_size": avg_pr_size / 600.0,                          # PRs too big to review well
        "approval_gate": gate_trigger_rate / 0.5,               # Gate triggering too often
    }

    return max(scores, key=scores.get)


async def metrics_agent(state: VelocityLoopState, db_session=None) -> VelocityLoopState:
    """
    Computes org-level velocity metrics and stores a daily snapshot.
    Can run standalone (scheduled) or as part of the PR pipeline.
    """
    log = logger.bind(agent="metrics", org=state["org_id"])

    if state.get("error"):
        return state

    log.info("Computing velocity metrics")

    try:
        # In pipeline mode: compute metrics from DB for this org
        # In demo mode: return computed mock metrics based on state
        if db_session is None:
            # Demo/test mode — compute from current PR state
            pr = state.get("pr_data", {})
            triage = state.get("triage_result", {})

            metrics: MetricsResult = {
                "total_prs_opened": 1,
                "ai_prs_opened": 1 if triage.get("is_ai_generated") else 0,
                "human_prs_opened": 0 if triage.get("is_ai_generated") else 1,
                "avg_pr_size_lines": float(
                    (pr.get("lines_added", 0) + pr.get("lines_removed", 0))
                ),
                "total_prs_merged": 0,
                "avg_time_to_first_review_hrs": 0.0,
                "avg_time_to_merge_hrs": 0.0,
                "avg_review_cycles": 1.0,
                "velocity_gap_score": 0.0,
                "bottleneck": "insufficient_data",
            }

        else:
            # Production mode — query from Postgres
            org_id = state["org_id"]
            cutoff = datetime.utcnow() - timedelta(days=30)

            result = await db_session.execute(text("""
                SELECT
                    COUNT(*) as total_prs,
                    SUM(CASE WHEN is_ai_generated THEN 1 ELSE 0 END) as ai_prs,
                    AVG(lines_added + lines_removed) as avg_size,
                    AVG(EXTRACT(EPOCH FROM (first_review_at - opened_at))/3600) as avg_review_hrs,
                    AVG(EXTRACT(EPOCH FROM (merged_at - opened_at))/3600) as avg_merge_hrs,
                    AVG(review_cycles) as avg_cycles,
                    SUM(CASE WHEN merged_at IS NOT NULL THEN 1 ELSE 0 END) as merged_prs,
                    AVG(CASE WHEN approval_gate_triggered THEN 1.0 ELSE 0.0 END) as gate_rate
                FROM pull_requests
                WHERE org_id = :org_id
                AND opened_at >= :cutoff
            """), {"org_id": org_id, "cutoff": cutoff})

            row = result.fetchone()

            avg_size = float(row.avg_size or 0)
            ai_prs = int(row.ai_prs or 0)
            total_prs = int(row.total_prs or 1)
            ai_ratio = ai_prs / total_prs
            avg_review_hrs = float(row.avg_review_hrs or 0)
            avg_cycles = float(row.avg_cycles or 1)
            gate_rate = float(row.gate_rate or 0)

            gap_score = calculate_velocity_gap(avg_size, ai_ratio, avg_review_hrs, avg_cycles)
            bottleneck = identify_bottleneck(avg_review_hrs, avg_cycles, avg_size, gate_rate)

            metrics: MetricsResult = {
                "total_prs_opened": total_prs,
                "ai_prs_opened": ai_prs,
                "human_prs_opened": total_prs - ai_prs,
                "avg_pr_size_lines": avg_size,
                "total_prs_merged": int(row.merged_prs or 0),
                "avg_time_to_first_review_hrs": avg_review_hrs,
                "avg_time_to_merge_hrs": float(row.avg_merge_hrs or 0),
                "avg_review_cycles": avg_cycles,
                "velocity_gap_score": gap_score,
                "bottleneck": bottleneck,
            }

        log.info(
            "Metrics computed",
            gap_score=metrics["velocity_gap_score"],
            bottleneck=metrics["bottleneck"],
        )

        return {
            **state,
            "metrics_result": metrics,
            "pipeline_complete": True,
            "messages": [
                f"✅ Metrics: Velocity gap score {metrics['velocity_gap_score']:.3f} — "
                f"Primary bottleneck: {metrics['bottleneck']}"
            ],
        }

    except Exception as e:
        log.error("Metrics agent failed", error=str(e))
        return {
            **state,
            "error": f"Metrics failed: {str(e)}",
            "messages": [f"❌ Metrics failed: {str(e)}"],
        }
