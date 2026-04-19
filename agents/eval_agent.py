"""
Eval Agent
----------
The leadership layer of VelocityLoop.

Runs weekly. Takes the accumulated metrics snapshots, compares
them to the prior week, and generates a plain-English brief that
a Director or VP can read in 2 minutes and act on.

This is the output that makes the whole system worth deploying.
No charts required. No dashboard navigation. Just signal.
"""

import anthropic
import json
import structlog
from datetime import datetime, timedelta
from config.settings import get_settings

logger = structlog.get_logger()
settings = get_settings()

EVAL_SYSTEM_PROMPT = """
You are a Chief of Staff for an engineering organization. 
You write weekly briefs for engineering directors and VPs.

Your briefs are:
- Direct. No hedging, no filler.
- Specific. Numbers, not vibes.
- Actionable. One clear recommendation per brief.
- Short. 250-350 words max.

You understand that individual developer speed and team delivery velocity 
are different metrics. A team where individuals are shipping more code faster 
but PRs are sitting unreviewed is NOT performing better — it's accumulating risk.

Your job is to surface that gap and tell the leader what to do about it.
"""


async def eval_agent(org_id: str, metrics_history: list[dict]) -> dict:
    """
    Generates a weekly leadership brief from metrics history.

    metrics_history: list of velocity_snapshots, most recent first.
    Needs at least 2 weeks of data for meaningful comparison.
    """
    log = logger.bind(agent="eval", org=org_id)

    if len(metrics_history) < 1:
        return {"error": "Insufficient data for evaluation"}

    current = metrics_history[0]
    prior = metrics_history[1] if len(metrics_history) > 1 else None

    log.info("Generating leadership brief", weeks_of_data=len(metrics_history))

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)

    # Compute week-over-week deltas
    deltas = {}
    if prior:
        for key in ["velocity_gap_score", "avg_time_to_first_review_hrs",
                    "avg_review_cycles", "ai_prs_opened", "total_prs_merged"]:
            curr_val = current.get(key, 0) or 0
            prior_val = prior.get(key, 0) or 0
            if prior_val != 0:
                deltas[key] = round(((curr_val - prior_val) / prior_val) * 100, 1)
            else:
                deltas[key] = 0

    user_prompt = f"""
Write a weekly engineering velocity brief for the week of {current.get('snapshot_date', 'this week')}.

CURRENT WEEK METRICS:
- Total PRs opened: {current.get('total_prs_opened', 0)}
- AI-generated PRs: {current.get('ai_prs_opened', 0)} ({round((current.get('ai_prs_opened', 0) / max(current.get('total_prs_opened', 1), 1)) * 100)}% of total)
- PRs merged: {current.get('total_prs_merged', 0)}
- Avg time to first review: {current.get('avg_time_to_first_review_hrs', 0):.1f} hours
- Avg review cycles: {current.get('avg_review_cycles', 0):.1f}
- Avg PR size: {current.get('avg_pr_size_lines', 0):.0f} lines
- Velocity gap score: {current.get('velocity_gap_score', 0):.3f} (0=no gap, 1=maximum gap)
- Primary bottleneck: {current.get('bottleneck', 'unknown')}

WEEK-OVER-WEEK CHANGES:
{json.dumps(deltas, indent=2) if deltas else "First week of data — no comparison available"}

PRIOR WEEK SUMMARY (if available):
{f"Velocity gap: {prior.get('velocity_gap_score', 0):.3f} | Bottleneck: {prior.get('bottleneck', 'unknown')}" if prior else "No prior data"}

Write the brief in this structure:
1. **This Week** (2-3 sentences: what the numbers say)
2. **The Gap** (1-2 sentences: where individual speed and team speed diverge)
3. **Primary Bottleneck** (1-2 sentences: what's actually causing the gap)
4. **Recommendation** (1 specific action the leader should take this week)

Be specific. Reference the actual numbers. Don't use phrases like "it's important to" or "we should consider."
"""

    try:
        response = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=600,
            system=EVAL_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_prompt}],
        )

        brief_text = response.content[0].text.strip()

        brief = {
            "org_id": org_id,
            "week_start": current.get("snapshot_date"),
            "brief_markdown": brief_text,
            "key_metrics": {
                "velocity_gap_score": current.get("velocity_gap_score"),
                "bottleneck": current.get("bottleneck"),
                "ai_pr_ratio": round(
                    (current.get("ai_prs_opened", 0) / max(current.get("total_prs_opened", 1), 1)),
                    2
                ),
                "avg_review_hrs": current.get("avg_time_to_first_review_hrs"),
            },
            "velocity_gap_delta": deltas.get("velocity_gap_score", 0),
            "top_bottleneck": current.get("bottleneck"),
            "generated_at": datetime.utcnow().isoformat(),
        }

        log.info("Leadership brief generated", gap_delta=brief["velocity_gap_delta"])
        return brief

    except Exception as e:
        log.error("Eval agent failed", error=str(e))
        return {"error": f"Eval failed: {str(e)}"}
