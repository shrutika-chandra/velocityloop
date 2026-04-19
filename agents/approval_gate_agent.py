"""
Approval Gate Agent
-------------------
The "progressive autonomy" pattern in practice.

For PRs above the complexity threshold, this agent:
1. Generates a structured review checklist based on the specific PR
2. Pre-fills what it can assess automatically
3. Flags what requires human judgment
4. Blocks merge until human explicitly approves

This is the architectural piece that prevents AI-generated code from silently
accumulating technical debt at the speed of code generation.
"""

import anthropic
import json
import structlog
from config.settings import get_settings
from agents.state import VelocityLoopState, ApprovalGateResult

logger = structlog.get_logger()
settings = get_settings()

GATE_SYSTEM_PROMPT = """
You are a principal engineer running a structured pre-merge review for a complex pull request.

Your job is to produce a specific, actionable review checklist for THIS PR — not a generic checklist.
Each item should reference actual aspects of this PR.

Pre-fill items you can assess from the diff and metadata.
Mark items as requiring human judgment when they involve business logic, 
architecture decisions, security implications, or production blast radius.

Return valid JSON only.
"""


async def approval_gate_agent(state: VelocityLoopState) -> VelocityLoopState:
    """
    Generates a structured approval checklist for complex PRs.
    Sets requires_human_approval = True to pause the pipeline.
    Human decision is injected via the API endpoint POST /gate/{pr_id}/decide
    """
    log = logger.bind(agent="approval_gate", pr=state["pr_number"])

    if state.get("error"):
        return state

    # Only trigger for PRs above complexity threshold
    if not state.get("requires_human_approval"):
        log.info("Approval gate not triggered — below complexity threshold")
        return {
            **state,
            "approval_gate_result": {
                "triggered": False,
                "checklist": [],
                "recommendation": "auto_approve",
                "human_decision": "approved",
            },
            "messages": ["✅ Approval Gate: Not triggered (complexity below threshold)"],
        }

    pr = state["pr_data"]
    triage = state["triage_result"]
    log.info("Approval gate triggered", complexity=triage["complexity_score"])

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)

    user_prompt = f"""
Generate a structured approval checklist for this PR.

PR: {pr['title']}
Author: {pr['author']}
Complexity score: {triage['complexity_score']:.2f}
Summary: {triage['summary']}
Risk flags identified: {json.dumps(triage['risk_flags'])}
AI generated: {triage['is_ai_generated']} ({triage.get('ai_tool', 'unknown')})

Lines: +{pr['lines_added']} / -{pr['lines_removed']}
Diff: {pr['diff_summary'][:2000] if pr['diff_summary'] else 'Not available'}

Return JSON in this exact format:
{{
  "checklist": [
    {{
      "category": "string (e.g. 'Test Coverage', 'Security', 'Architecture')",
      "item": "specific thing to verify for THIS PR",
      "auto_assessed": true/false,
      "passed": true/false/null (null if requires human),
      "notes": "specific observation or what human needs to check"
    }}
  ],
  "recommendation": "approve | block | review_required",
  "summary": "1-2 sentence gate assessment"
}}

Include 5-8 checklist items. Be specific to this PR, not generic.
"""

    try:
        response = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=1500,
            system=GATE_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_prompt}],
        )

        raw = response.content[0].text.strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]

        result = json.loads(raw.strip())

        gate_result: ApprovalGateResult = {
            "triggered": True,
            "checklist": result.get("checklist", []),
            "recommendation": result.get("recommendation", "review_required"),
            "human_decision": None,  # Awaiting human input
        }

        log.info(
            "Approval gate checklist generated",
            items=len(gate_result["checklist"]),
            recommendation=gate_result["recommendation"],
        )

        return {
            **state,
            "approval_gate_result": gate_result,
            "requires_human_approval": True,  # Pipeline pauses here
            "messages": [
                f"⏸️ Approval Gate: {len(gate_result['checklist'])} items — "
                f"Recommendation: {gate_result['recommendation']} — Awaiting human decision"
            ],
        }

    except Exception as e:
        log.error("Approval gate failed", error=str(e))
        return {
            **state,
            "error": f"Approval gate failed: {str(e)}",
            "messages": [f"❌ Approval Gate failed: {str(e)}"],
        }
