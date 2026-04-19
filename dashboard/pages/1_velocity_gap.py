"""
Page 1: Velocity Gap
Individual speed vs team delivery velocity — the core metric.
"""

import streamlit as st
import httpx
import plotly.graph_objects as go
import pandas as pd
import os

st.set_page_config(page_title="Velocity Gap · VelocityLoop", layout="wide")

API_URL = os.getenv("API_URL", "http://localhost:8000")
ORG_ID = os.getenv("ORG_ID", "demo-org")

st.title("📊 Velocity Gap")
st.caption("Where individual AI productivity and team delivery diverge")

# ── Fetch data ───────────────────────────────────────────────────────────────

@st.cache_data(ttl=300)
def fetch_metrics(org_id: str):
    try:
        r = httpx.post(f"{API_URL}/metrics/snapshot", json={"org_id": org_id, "days": 56})
        r.raise_for_status()
        return r.json()["snapshots"]
    except Exception as e:
        st.error(f"Could not fetch metrics: {e}")
        return []

snapshots = fetch_metrics(ORG_ID)

if not snapshots:
    st.warning("No data yet. Run the pipeline on some PRs to see metrics.")
    st.stop()

df = pd.DataFrame(snapshots)
df = df.sort_values("snapshot_date")

# ── KPI row ───────────────────────────────────────────────────────────────────

latest = df.iloc[-1]
prior = df.iloc[-2] if len(df) > 1 else None

col1, col2, col3, col4 = st.columns(4)

with col1:
    gap = latest["velocity_gap_score"]
    delta = round(gap - prior["velocity_gap_score"], 3) if prior is not None else None
    st.metric(
        "Velocity Gap Score",
        f"{gap:.3f}",
        delta=f"{delta:+.3f}" if delta is not None else None,
        delta_color="inverse",
        help="0 = no gap. 1 = maximum gap. Higher = individual speed outpacing team delivery."
    )

with col2:
    ai_ratio = round(latest["ai_prs_opened"] / max(latest["total_prs_opened"], 1) * 100)
    st.metric("AI-Generated PRs", f"{ai_ratio}%", help="Share of PRs with AI-generated code this week")

with col3:
    review_hrs = latest["avg_time_to_first_review_hrs"]
    delta_r = round(review_hrs - prior["avg_time_to_first_review_hrs"], 1) if prior is not None else None
    st.metric(
        "Avg Time to First Review",
        f"{review_hrs:.1f}h",
        delta=f"{delta_r:+.1f}h" if delta_r is not None else None,
        delta_color="inverse",
    )

with col4:
    cycles = latest["avg_review_cycles"]
    st.metric("Avg Review Cycles", f"{cycles:.1f}", help="Avg number of review rounds per PR")

st.markdown("---")

# ── Main chart: Individual vs Team velocity ────────────────────────────────

fig = go.Figure()

# Individual velocity proxy: PRs opened per week
fig.add_trace(go.Scatter(
    x=df["snapshot_date"],
    y=df["total_prs_opened"],
    name="PRs Opened (Individual Output)",
    line=dict(color="#4F46E5", width=2.5),
    mode="lines+markers",
))

# AI-generated subset
fig.add_trace(go.Scatter(
    x=df["snapshot_date"],
    y=df["ai_prs_opened"],
    name="AI-Generated PRs",
    line=dict(color="#818CF8", width=2, dash="dot"),
    mode="lines+markers",
))

# Team velocity proxy: PRs merged per week
fig.add_trace(go.Scatter(
    x=df["snapshot_date"],
    y=df["total_prs_merged"],
    name="PRs Merged (Team Delivery)",
    line=dict(color="#10B981", width=2.5),
    mode="lines+markers",
))

# Shade the gap
fig.add_trace(go.Scatter(
    x=pd.concat([df["snapshot_date"], df["snapshot_date"].iloc[::-1]]),
    y=pd.concat([df["total_prs_opened"], df["total_prs_merged"].iloc[::-1]]),
    fill="toself",
    fillcolor="rgba(239,68,68,0.08)",
    line=dict(color="rgba(255,255,255,0)"),
    name="The Gap",
    showlegend=True,
))

fig.update_layout(
    title="Individual Output vs Team Delivery Velocity",
    xaxis_title="Week",
    yaxis_title="Pull Requests",
    legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    height=420,
    plot_bgcolor="rgba(0,0,0,0)",
    paper_bgcolor="rgba(0,0,0,0)",
)

st.plotly_chart(fig, use_container_width=True)

# ── Velocity gap score over time ──────────────────────────────────────────

fig2 = go.Figure()

fig2.add_trace(go.Scatter(
    x=df["snapshot_date"],
    y=df["velocity_gap_score"],
    name="Velocity Gap Score",
    line=dict(color="#EF4444", width=2.5),
    fill="tozeroy",
    fillcolor="rgba(239,68,68,0.1)",
    mode="lines+markers",
))

fig2.add_hline(
    y=0.5,
    line_dash="dash",
    line_color="orange",
    annotation_text="Attention threshold",
    annotation_position="bottom right",
)

fig2.update_layout(
    title="Velocity Gap Score Over Time",
    xaxis_title="Week",
    yaxis_title="Gap Score (0 = no gap, 1 = maximum)",
    yaxis=dict(range=[0, 1]),
    height=320,
    plot_bgcolor="rgba(0,0,0,0)",
    paper_bgcolor="rgba(0,0,0,0)",
)

st.plotly_chart(fig2, use_container_width=True)

# ── PR Analysis ─────────────────────────────────────────────────────────────

st.markdown("---")
st.subheader("Analyze a specific PR")

with st.form("pr_form"):
    col_a, col_b, col_c = st.columns(3)
    with col_a:
        repo = st.text_input("Repository", placeholder="owner/repo-name")
    with col_b:
        pr_number = st.number_input("PR Number", min_value=1, value=1, step=1)
    with col_c:
        st.write("")
        st.write("")
        submitted = st.form_submit_button("🔍 Run VelocityLoop Pipeline")

if submitted and repo:
    with st.spinner("Running pipeline... ingest → triage → approval gate → metrics"):
        try:
            r = httpx.post(f"{API_URL}/analyze/pr", json={
                "org_id": ORG_ID,
                "repo": repo,
                "pr_number": int(pr_number),
            }, timeout=60)
            result = r.json()

            if result.get("error"):
                st.error(f"Pipeline error: {result['error']}")
            elif result.get("paused_for_human"):
                st.warning("⏸️ Pipeline paused — Approval Gate triggered. Review required.")
                st.json(result.get("state", {}).get("approval_gate_result", {}))
            else:
                st.success("✅ Pipeline complete")
                state = result.get("state", {})

                if state.get("triage_result"):
                    t = state["triage_result"]
                    st.markdown(f"**Summary:** {t['summary']}")
                    st.markdown(f"**Complexity:** {t['complexity_score']:.2f} · "
                               f"**Est. review time:** {t['estimated_review_minutes']} min")
                    if t.get("risk_flags"):
                        st.warning("Risk flags: " + " · ".join(t["risk_flags"]))

        except Exception as e:
            st.error(f"API error: {e}")
