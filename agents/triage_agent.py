"""
Triage Agent
------------
Reads PR data from state, uses Claude to:
- Summarize the change in plain English
- Score complexity (0.0 - 1.0)
- Estimate review time
- Suggest the right reviewer
- Flag risks

This is what makes large AI-generated PRs reviewable without drowning engineers.
"""

import anthropic
import json
import structlog
from config.settings import get_settings
from agents.state import VelocityLoopState, TriageResult

logger = structlog.get_logger()
settings = get_settings()

TRIAGE_SYSTEM_PROMPT = """
You are a senior staff engineer triaging pull requests for an engineering team.
Your job is to make code review faster and more focused — especially for AI-generated code
which tends to be larger and more mechanical than human-written PRs.

You will analyze a PR and return a structured JSON assessment. Be direct and specific.
Flag real risks, not generic ones. Your complexity score should reflect actual review burden,
not just lines of code — a 500-line refactor of boilerplate is less complex than 50 lines
touching auth or payment logic.

Always return valid JSON matching the schema provided.
"""

TRIAGE_SCHEMA = {
    "summary": "2-3 sentence plain English summary of what this PR does and why",
    "complexity_score": "float between 0.0 (trivial) and 1.0 (extremely complex)",
    "estimated_review_minutes": "integer — realistic minutes for a thorough review",
    "suggested_reviewer": "string or null — based on changed files and domain",
    "risk_flags": "array of specific risks — empty array if none",
    "is_ai_generated": "boolean",
    "ai_tool": "string or null — copilot | cursor | claude | unknown"
}


async def triage_agent(state: VelocityLoopState) -> VelocityLoopState:
    """
    Analyzes the PR and produces a structured triage result.
    Runs after GitHub Ingest Agent.
    """
    log = logger.bind(agent="triage", pr=state["pr_number"])

    if state.get("error"):
        log.info("Skipping triage — upstream error")
        return state

    pr = state["pr_data"]
    log.info("Starting triage", lines=pr["lines_added"] + pr["lines_removed"])

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)

    user_prompt = f"""
Analyze this pull request and return a JSON assessment matching this schema:
{json.dumps(TRIAGE_SCHEMA, indent=2)}

PR DETAILS:
Title: {pr['title']}
Author: {pr['author']}
Lines added: {pr['lines_added']} | Lines removed: {pr['lines_removed']}

PR Description:
{pr['body'] or 'No description provided.'}

Diff Summary:
{pr['diff_summary'] or 'Not available.'}

Commits ({len(pr['commits'])} total):
{json.dumps([c.get('message', '') for c in pr['commits'][:10]], indent=2)}

Existing check runs:
{json.dumps([{'name': c.get('name'), 'status': c.get('status')} for c in pr['check_runs']], indent=2)}

Return ONLY valid JSON. No preamble, no explanation.
"""

    try:
        response = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=1000,
            system=TRIAGE_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_prompt}],
        )

        raw = response.content[0].text.strip()

        # Strip markdown fences if present
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]

        result = json.loads(raw.strip())

        triage_result: TriageResult = {
            "summary": result.get("summary", ""),
            "complexity_score": float(result.get("complexity_score", 0.5)),
            "estimated_review_minutes": int(result.get("estimated_review_minutes", 30)),
            "suggested_reviewer": result.get("suggested_reviewer"),
            "risk_flags": result.get("risk_flags", []),
            "is_ai_generated": result.get("is_ai_generated", False),
            "ai_tool": result.get("ai_tool"),
        }

        complexity = triage_result["complexity_score"]
        requires_gate = complexity >= settings.complexity_threshold

        log.info(
            "Triage complete",
            complexity=complexity,
            requires_gate=requires_gate,
            risks=len(triage_result["risk_flags"]),
        )

        return {
            **state,
            "triage_result": triage_result,
            "requires_human_approval": requires_gate,
            "messages": [
                f"✅ Triage: Complexity {complexity:.2f} — "
                f"{'⚠️ Approval gate triggered' if requires_gate else '✓ Below threshold'}"
            ],
        }

    except Exception as e:
        log.error("Triage failed", error=str(e))
        return {
            **state,
            "error": f"Triage failed: {str(e)}",
            "messages": [f"❌ Triage failed: {str(e)}"],
        }
