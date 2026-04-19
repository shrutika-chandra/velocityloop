"""
VelocityLoop Orchestrator
-------------------------
LangGraph pipeline wiring all 5 agents.

Flow:
  ingest → triage → [conditional] approval_gate → metrics → END

The approval gate introduces a HUMAN-IN-THE-LOOP interrupt:
  - If complexity >= threshold: pipeline pauses at approval gate
  - Human decision injected via API: POST /gate/{pr_id}/decide
  - Pipeline resumes to metrics
  - If complexity < threshold: gate is bypassed automatically

This is the "progressive autonomy" pattern — not full autonomy,
not manual gates for everything. Gates where it matters.
"""

from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver
from agents.state import VelocityLoopState
from agents.ingest_agent import github_ingest_agent
from agents.triage_agent import triage_agent
from agents.approval_gate_agent import approval_gate_agent
from agents.metrics_agent import metrics_agent
import structlog

logger = structlog.get_logger()


def route_after_triage(state: VelocityLoopState) -> str:
    """
    Conditional routing after triage:
    - Error: go to END
    - High complexity: trigger approval gate
    - Low complexity: skip gate, go straight to metrics
    """
    if state.get("error"):
        return "end"
    if state.get("requires_human_approval"):
        return "approval_gate"
    return "metrics"


def route_after_gate(state: VelocityLoopState) -> str:
    """
    After approval gate:
    - Awaiting human: pause (LangGraph interrupt)
    - Human approved: proceed to metrics
    - Human blocked: go to END
    - Error: go to END
    """
    if state.get("error"):
        return "end"

    gate = state.get("approval_gate_result", {})
    human_decision = gate.get("human_decision")

    if human_decision is None:
        # Interrupt — pipeline pauses here waiting for human input
        return "await_human"
    elif human_decision == "approved":
        return "metrics"
    else:
        return "end"


def build_pipeline() -> StateGraph:
    """
    Constructs the LangGraph pipeline.
    Returns a compiled graph ready to invoke.
    """
    workflow = StateGraph(VelocityLoopState)

    # Register all agents as nodes
    workflow.add_node("ingest", github_ingest_agent)
    workflow.add_node("triage", triage_agent)
    workflow.add_node("approval_gate", approval_gate_agent)
    workflow.add_node("metrics", metrics_agent)

    # Entry point
    workflow.set_entry_point("ingest")

    # Linear flow: ingest → triage
    workflow.add_edge("ingest", "triage")

    # Conditional routing after triage
    workflow.add_conditional_edges(
        "triage",
        route_after_triage,
        {
            "approval_gate": "approval_gate",
            "metrics": "metrics",
            "end": END,
        }
    )

    # Conditional routing after approval gate
    # "await_human" maps to the same approval_gate node — pipeline will
    # be interrupted by LangGraph's checkpointer and resumed after human input
    workflow.add_conditional_edges(
        "approval_gate",
        route_after_gate,
        {
            "await_human": END,    # Pipeline checkpointed — resumes on human decision
            "metrics": "metrics",
            "end": END,
        }
    )

    # Metrics always ends the pipeline
    workflow.add_edge("metrics", END)

    return workflow


# Memory checkpointer — enables pipeline interruption and resumption
checkpointer = MemorySaver()

# Compiled pipeline — use this in the API
pipeline = build_pipeline().compile(
    checkpointer=checkpointer,
    interrupt_before=["approval_gate"],  # Pause BEFORE gate runs if gate is needed
)


async def run_pipeline(
    org_id: str,
    repo: str,
    pr_number: int,
    thread_id: str | None = None,
) -> dict:
    """
    Entry point for running the VelocityLoop pipeline on a PR.

    thread_id: used for checkpointing. Pass the same thread_id to resume
               an interrupted pipeline after human approval gate decision.
    """
    import uuid
    thread_id = thread_id or str(uuid.uuid4())

    initial_state: VelocityLoopState = {
        "org_id": org_id,
        "repo": repo,
        "pr_number": pr_number,
        "pr_data": None,
        "triage_result": None,
        "approval_gate_result": None,
        "metrics_result": None,
        "messages": [],
        "requires_human_approval": False,
        "pipeline_complete": False,
        "error": None,
    }

    config = {"configurable": {"thread_id": thread_id}}

    logger.info("Pipeline starting", thread_id=thread_id, pr=pr_number, repo=repo)

    final_state = await pipeline.ainvoke(initial_state, config=config)

    logger.info(
        "Pipeline complete",
        thread_id=thread_id,
        paused=final_state.get("requires_human_approval"),
        error=final_state.get("error"),
    )

    return {
        "thread_id": thread_id,
        "state": final_state,
        "paused_for_human": final_state.get("requires_human_approval") and
                            not final_state.get("approval_gate_result", {}).get("human_decision"),
        "complete": final_state.get("pipeline_complete", False),
        "messages": final_state.get("messages", []),
        "error": final_state.get("error"),
    }


async def resume_pipeline(thread_id: str, human_decision: str, decided_by: str) -> dict:
    """
    Resumes a pipeline that was paused at the approval gate.
    Called after a human makes their decision via the API.

    human_decision: 'approved' | 'blocked'
    """
    config = {"configurable": {"thread_id": thread_id}}

    # Get current state from checkpoint
    current = pipeline.get_state(config)
    if not current:
        return {"error": f"No pipeline found for thread_id: {thread_id}"}

    # Inject human decision into state
    pipeline.update_state(
        config,
        {
            "approval_gate_result": {
                **current.values.get("approval_gate_result", {}),
                "human_decision": human_decision,
                "decided_by": decided_by,
            },
            "requires_human_approval": False,
        }
    )

    # Resume pipeline from where it paused
    final_state = await pipeline.ainvoke(None, config=config)

    return {
        "thread_id": thread_id,
        "resumed": True,
        "human_decision": human_decision,
        "complete": final_state.get("pipeline_complete", False),
        "messages": final_state.get("messages", []),
        "error": final_state.get("error"),
    }
