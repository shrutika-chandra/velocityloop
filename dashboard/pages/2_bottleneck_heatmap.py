"""
Page 2: Bottleneck Heatmap
Where is AI-generated code getting stuck across repos?
"""

import streamlit as st
import httpx
import plotly.graph_objects as go
import plotly.express as px
import pandas as pd
import os

st.set_page_config(page_title="Bottleneck Heatmap · VelocityLoop", layout="wide")

API_URL = os.getenv("API_URL", "http://localhost:8000")
ORG_ID = os.getenv("ORG_ID", "demo-org")

st.title("🔥 Bottleneck Heatmap")
st.caption("Where AI-generated code accumulates the most friction")


@st.cache_data(ttl=300)
def fetch_bottleneck_data(org_id: str):
    try:
        r = httpx.get(f"{API_URL}/metrics/bottleneck/{org_id}")
        r.raise_for_status()
        return r.json()["repos"]
    except Exception as e:
        st.error(f"Could not fetch bottleneck data: {e}")
        return []


repos = fetch_bottleneck_data(ORG_ID)

if not repos:
    st.warning("No data yet.")
    st.stop()

df = pd.DataFrame(repos)
df = df.sort_values("velocity_gap", ascending=False)

# ── Heatmap: velocity gap by repo ─────────────────────────────────────────

fig = px.bar(
    df,
    x="repo",
    y="velocity_gap",
    color="velocity_gap",
    color_continuous_scale=["#10B981", "#F59E0B", "#EF4444"],
    range_color=[0, 1],
    text=df["primary_bottleneck"],
    title="Velocity Gap Score by Repository",
    labels={"velocity_gap": "Gap Score", "repo": "Repository"},
)

fig.update_traces(textposition="outside")
fig.update_layout(
    height=380,
    plot_bgcolor="rgba(0,0,0,0)",
    paper_bgcolor="rgba(0,0,0,0)",
    coloraxis_showscale=True,
    coloraxis_colorbar=dict(title="Gap Score"),
)

st.plotly_chart(fig, use_container_width=True)

# ── Bubble chart: PR volume vs review time ─────────────────────────────────

st.markdown("---")
st.subheader("PR Volume vs Review Time")
st.caption("Bubble size = proportion of AI-generated PRs")

fig2 = go.Figure()

for _, row in df.iterrows():
    ai_ratio = row["ai_prs"] / max(row["total_prs"], 1)
    color = "#EF4444" if row["velocity_gap"] > 0.5 else "#F59E0B" if row["velocity_gap"] > 0.3 else "#10B981"

    fig2.add_trace(go.Scatter(
        x=[row["total_prs"]],
        y=[row["avg_review_hrs"]],
        mode="markers+text",
        marker=dict(
            size=20 + (ai_ratio * 40),
            color=color,
            opacity=0.7,
            line=dict(width=1, color="white"),
        ),
        text=[row["repo"]],
        textposition="top center",
        name=row["repo"],
        showlegend=False,
        hovertemplate=(
            f"<b>{row['repo']}</b><br>"
            f"Total PRs: {row['total_prs']}<br>"
            f"AI PRs: {row['ai_prs']} ({round(ai_ratio*100)}%)<br>"
            f"Avg review time: {row['avg_review_hrs']:.1f}h<br>"
            f"Review cycles: {row['avg_review_cycles']:.1f}<br>"
            f"Primary bottleneck: {row['primary_bottleneck']}<extra></extra>"
        ),
    ))

fig2.update_layout(
    xaxis_title="Total PRs (last 30 days)",
    yaxis_title="Avg Time to First Review (hours)",
    height=400,
    plot_bgcolor="rgba(0,0,0,0)",
    paper_bgcolor="rgba(0,0,0,0)",
)

fig2.add_hline(y=24, line_dash="dash", line_color="orange",
               annotation_text="24h threshold", annotation_position="bottom right")

st.plotly_chart(fig2, use_container_width=True)

# ── Bottleneck breakdown table ────────────────────────────────────────────

st.markdown("---")
st.subheader("Repo Breakdown")

bottleneck_labels = {
    "review_queue": "🕐 Review Queue",
    "review_churn": "🔄 Review Churn",
    "pr_size": "📦 PR Size",
    "approval_gate": "⏸️ Approval Gate",
}

display_df = df.copy()
display_df["primary_bottleneck"] = display_df["primary_bottleneck"].map(
    lambda x: bottleneck_labels.get(x, x)
)
display_df["ai_ratio"] = (display_df["ai_prs"] / display_df["total_prs"].clip(lower=1) * 100).round(0).astype(int).astype(str) + "%"
display_df["velocity_gap"] = display_df["velocity_gap"].round(3)
display_df["avg_review_hrs"] = display_df["avg_review_hrs"].round(1)

st.dataframe(
    display_df[["repo", "total_prs", "ai_ratio", "avg_review_hrs",
                "avg_review_cycles", "velocity_gap", "primary_bottleneck"]].rename(columns={
        "repo": "Repository",
        "total_prs": "Total PRs",
        "ai_ratio": "AI Ratio",
        "avg_review_hrs": "Avg Review (hrs)",
        "avg_review_cycles": "Review Cycles",
        "velocity_gap": "Gap Score",
        "primary_bottleneck": "Primary Bottleneck",
    }),
    use_container_width=True,
    hide_index=True,
)
