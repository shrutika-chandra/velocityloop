"""
GitHub Ingest Agent
-------------------
Uses the GitHub MCP server to pull PR data into VelocityLoop state.
No custom GitHub API wrappers — the MCP server handles everything.
"""

import anthropic
import json
import structlog
from config.settings import get_settings
from agents.state import VelocityLoopState, PRData

logger = structlog.get_logger()
settings = get_settings()


def detect_ai_generated(commits: list[dict], pr_body: str) -> tuple[bool, str | None]:
    """
    Heuristic detection of AI-generated code.
    Checks commit messages, PR body, and co-author metadata.
    Doesn't require engineers to change their workflow.
    """
    body_lower = (pr_body or "").lower()
    keywords = settings.ai_detection_keywords

    for commit in commits:
        message = (commit.get("message") or "").lower()
        for kw in keywords:
            if kw in message or kw in body_lower:
                tool = None
                if "copilot" in kw:
                    tool = "copilot"
                elif "cursor" in kw:
                    tool = "cursor"
                elif "claude" in kw:
                    tool = "claude"
                return True, tool

    return False, None


async def github_ingest_agent(state: VelocityLoopState) -> VelocityLoopState:
    """
    Calls GitHub MCP server via Anthropic API to fetch PR data.
    Uses claude-sonnet-4-6 as the agent backbone.
    """
    log = logger.bind(agent="github_ingest", pr=state["pr_number"], repo=state["repo"])
    log.info("Starting GitHub ingest")

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)

    prompt = f"""
    Fetch comprehensive data for PR #{state['pr_number']} in the repository {state['repo']} 
    under the GitHub org {settings.github_org}.

    Use the available GitHub tools to retrieve:
    1. PR metadata (title, body, author, opened_at, lines added/removed)
    2. The PR diff summary (files changed, key changes)
    3. All commits on this PR (messages, authors)
    4. Existing reviews and their states
    5. Check run results (CI status)

    Return a JSON object with all this data structured clearly.
    """

    try:
        response = client.beta.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=4096,
            tools=[],  # GitHub MCP tools injected via MCP server connection
            mcp_servers=[
                {
                    "type": "url",
                    "url": "https://api.githubcopilot.com/mcp/",
                    "name": "github",
                    "authorization_token": settings.github_token,
                }
            ],
            messages=[{"role": "user", "content": prompt}],
            betas=["mcp-client-2025-04-04"],
        )

        # Extract the structured PR data from the response
        raw_text = ""
        for block in response.content:
            if hasattr(block, "text"):
                raw_text += block.text

        # Parse the JSON from Claude's response
        import re
        json_match = re.search(r'\{.*\}', raw_text, re.DOTALL)
        if json_match:
            raw_data = json.loads(json_match.group())
        else:
            raw_data = {}

        commits = raw_data.get("commits", [])
        pr_body = raw_data.get("body", "")
        is_ai, ai_tool = detect_ai_generated(commits, pr_body)

        pr_data: PRData = {
            "org_id": state["org_id"],
            "github_pr_id": state["pr_number"],
            "repo": state["repo"],
            "title": raw_data.get("title", ""),
            "author": raw_data.get("author", ""),
            "body": pr_body,
            "diff_summary": raw_data.get("diff_summary", ""),
            "lines_added": raw_data.get("lines_added", 0),
            "lines_removed": raw_data.get("lines_removed", 0),
            "opened_at": raw_data.get("opened_at", ""),
            "commits": commits,
            "existing_reviews": raw_data.get("reviews", []),
            "check_runs": raw_data.get("check_runs", []),
        }

        log.info("GitHub ingest complete", is_ai=is_ai, ai_tool=ai_tool)

        return {
            **state,
            "pr_data": pr_data,
            "messages": [f"✅ GitHub Ingest: Fetched PR #{state['pr_number']} — {pr_data['title']}"],
        }

    except Exception as e:
        log.error("GitHub ingest failed", error=str(e))
        return {
            **state,
            "error": f"GitHub ingest failed: {str(e)}",
            "messages": [f"❌ GitHub Ingest failed: {str(e)}"],
        }
