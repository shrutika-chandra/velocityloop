"""
VelocityLoop Dashboard — Home
"""

import streamlit as st

st.set_page_config(
    page_title="VelocityLoop",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.title("⚡ VelocityLoop")
st.subheader("Individual AI speed ≠ Team delivery velocity. Here's the gap.")

st.markdown("---")

col1, col2, col3 = st.columns(3)

with col1:
    st.page_link("pages/1_velocity_gap.py", label="📊 Velocity Gap", icon="📊")
    st.caption("Individual vs team speed over time")

with col2:
    st.page_link("pages/2_bottleneck_heatmap.py", label="🔥 Bottleneck Heatmap", icon="🔥")
    st.caption("Where AI-generated code is getting stuck")

with col3:
    st.page_link("pages/3_leadership_brief.py", label="📋 Leadership Brief", icon="📋")
    st.caption("Weekly synthesis from the Eval Agent")

st.markdown("---")
st.caption("Built with LangGraph · Claude API · GitHub MCP Server")
