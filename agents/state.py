from typing import TypedDict, Optional, Annotated
from datetime import datetime
import operator


class PRData(TypedDict):
    """Raw PR data fetched from GitHub via MCP"""
    org_id: str
    github_pr_id: int
    repo: str
    title: str
    author: str
    body: str
    diff_summary: str
    lines_added: int
    lines_removed: int
    opened_at: str
    commits: list[dict]
    existing_reviews: list[dict]
    check_runs: list[dict]


class TriageResult(TypedDict):
    summary: str
    complexity_score: float          # 0.0 - 1.0
    estimated_review_minutes: int
    suggested_reviewer: Optional[str]
    risk_flags: list[str]
    is_ai_generated: bool
    ai_tool: Optional[str]


class ApprovalGateResult(TypedDict):
    triggered: bool
    checklist: list[dict]            # [{item, passed, notes}]
    recommendation: str              # 'approve' | 'block' | 'review_required'
    human_decision: Optional[str]    # set after human reviews


class MetricsResult(TypedDict):
    total_prs_opened: int
    ai_prs_opened: int
    human_prs_opened: int
    avg_pr_size_lines: float
    total_prs_merged: int
    avg_time_to_first_review_hrs: float
    avg_time_to_merge_hrs: float
    avg_review_cycles: float
    velocity_gap_score: float
    bottleneck: str


class VelocityLoopState(TypedDict):
    """
    Shared state flowing through the LangGraph pipeline.
    Each agent reads from and writes to this state.
    """
    # Input
    org_id: str
    repo: str
    pr_number: int

    # Set by GitHub Ingest Agent
    pr_data: Optional[PRData]

    # Set by Triage Agent
    triage_result: Optional[TriageResult]

    # Set by Approval Gate Agent
    approval_gate_result: Optional[ApprovalGateResult]

    # Set by Metrics Agent
    metrics_result: Optional[MetricsResult]

    # Accumulated messages for debugging/audit
    messages: Annotated[list[str], operator.add]

    # Flow control
    requires_human_approval: bool
    pipeline_complete: bool
    error: Optional[str]
