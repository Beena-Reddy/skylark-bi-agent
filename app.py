"""
Skylark BI -- conversational business intelligence over monday.com.

The one design decision worth naming: data confidence is not hidden behind a
tooltip. Caveats sit directly under the answer that needs them, in the same
visual weight as the number. An executive who reads "Rs 12.67 crore" without
reading "only 51% of booked value has been invoiced" has been misled by the
interface, not by the data.
"""
from __future__ import annotations

import logging

import streamlit as st

st.set_page_config(
    page_title="Skylark BI",
    page_icon="◈",
    layout="centered",
    initial_sidebar_state="expanded"
)

from src.agent import Agent, Turn
from src.briefing import briefing_to_markdown, leadership_briefing
from src.config import settings
from src.datasource import DataSource
from src.llm.base import LLMError
from src.llm.factory import build_provider
from src.monday_client import MondayError
from src.quality import audit

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")


STYLE = """
<style>
  :root {
    --ink:      #0F1D2B;
    --slate:    #5B6B7C;
    --line:     #DCE3EA;
    --signal:   #B4681A;   /* caveats: amber, reads as "attend to this" */
    --survey:   #16706A;   /* confirmations */
    --paper:    #F7F9FB;
  }
  .block-container { padding-top: 2.4rem; max-width: 52rem; }
  h1, h2, h3 { color: var(--ink); letter-spacing: -0.015em; }
  .masthead {
    border-bottom: 2px solid var(--ink);
    padding-bottom: .55rem; margin-bottom: .35rem;
  }
  .masthead .title {
    font-size: 1.55rem; font-weight: 700; color: var(--ink); line-height: 1.1;
  }
  .masthead .sub {
    font-size: .82rem; color: var(--slate); margin-top: .28rem;
  }
  .caveat {
    border-left: 3px solid var(--signal);
    background: #FDF6EC;
    padding: .6rem .8rem; margin: .55rem 0 .2rem 0;
    font-size: .86rem; color: #4A3312; border-radius: 0 4px 4px 0;
  }
  .caveat b { color: var(--signal); }
  .stat-strip {
    display: flex; gap: .5rem; flex-wrap: wrap; margin: .3rem 0 1rem 0;
  }
  .chip {
    font-size: .72rem; padding: .2rem .55rem; border-radius: 3px;
    border: 1px solid var(--line); color: var(--slate); background: var(--paper);
  }
  .chip.live   { border-color: var(--survey); color: var(--survey); }
  .chip.stale  { border-color: var(--signal); color: var(--signal); }
  .stButton button { border-radius: 4px; }
  footer, #MainMenu { visibility: hidden; }
</style>
"""
st.markdown(STYLE, unsafe_allow_html=True)

STARTERS = [
    "How's our pipeline looking for the energy sector this quarter?",
    "Which sector is performing best right now?",
    "How much have we billed versus what we've booked?",
    "What's at risk in delivery right now?",
    "How much can I trust this data?",
]


# ------------------------------------------------------------------ resources
@st.cache_resource(show_spinner=False)
def get_source() -> DataSource:
    return DataSource(settings)


@st.cache_resource(show_spinner=False)
def get_agent() -> Agent:
    return Agent(build_provider(settings), settings)


def config_gate() -> bool:
    """Refuse to start on a broken config, and say exactly what is missing."""
    problems = settings.validate()
    if not problems:
        return True
    st.markdown('<div class="masthead"><div class="title">Skylark BI</div>'
                '<div class="sub">Setup needed before this can run</div></div>',
                unsafe_allow_html=True)
    st.error("The app is missing configuration it needs to start.")
    for p in problems:
        st.markdown(f"- {p}")
    st.markdown(
        "Set these as environment variables locally, or in **Manage app > "
        "Settings > Secrets** on Streamlit Cloud. The README has the exact "
        "template."
    )
    return False


# ---------------------------------------------------------------------- shell
if not config_gate():
    st.stop()

st.markdown(
    '<div class="masthead">'
    '<div class="title">Skylark BI</div>'
    '<div class="sub">Ask about pipeline, revenue, sectors or delivery. '
    'Answers come from your live monday.com boards.</div>'
    "</div>",
    unsafe_allow_html=True,
)

source = get_source()

# ------------------------------------------------------------------- sidebar
with st.sidebar:
    st.subheader("Connection")
    health = source.health()
    if health.get("ok"):
        st.success(f"monday.com connected as {health.get('who')}")
    else:
        st.error(health.get("error", "Not connected"))

    st.caption(f"Model: {settings.llm_provider} "
               f"({settings.gemini_model if settings.llm_provider == 'gemini' else settings.groq_model})")

    if st.button("Refresh board data", use_container_width=True):
        source.invalidate()
        st.cache_data.clear()
        st.rerun()

    st.divider()
    st.subheader("Leadership update")
    st.caption("One-pass briefing: position, movement, risks, decisions, and "
               "how far to trust each number.")
    make_brief = st.button("Generate briefing", use_container_width=True,
                           type="primary")

    st.divider()
    if st.button("Clear conversation", use_container_width=True):
        st.session_state.pop("history", None)
        st.session_state.pop("display", None)
        st.rerun()

# --------------------------------------------------------------- load dataset
try:
    with st.spinner("Reading your monday.com boards..."):
        dataset = source.load()
except MondayError as exc:
    st.error(str(exc))
    st.stop()

report = audit(dataset)
high = report.high()

st.markdown(
    f'<div class="stat-strip">'
    f'<span class="chip live">{len(dataset.deals)} deals</span>'
    f'<span class="chip live">{len(dataset.work_orders)} work orders</span>'
    f'<span class="chip">source: {dataset.source}</span>'
    f'<span class="chip {"stale" if high else ""}">'
    f'{len(report.findings)} data quality notes</span>'
    f"</div>",
    unsafe_allow_html=True,
)

if high:
    with st.expander(f"{len(high)} issue(s) that affect how you should read these numbers"):
        for f in high:
            st.markdown(f"- {f.message}")
        st.caption("Ask \u201chow much can I trust this data\u201d for the full audit.")

# -------------------------------------------------------------------- history
st.session_state.setdefault("history", [])      # list[Turn] for the model
st.session_state.setdefault("display", [])      # list[dict] for the screen

if not st.session_state["display"]:
    st.caption("Try one of these, or ask your own question.")
    cols = st.columns(2)
    for i, q in enumerate(STARTERS[:4]):
        if cols[i % 2].button(q, key=f"starter_{i}", use_container_width=True):
            st.session_state["pending"] = q
            st.rerun()

for msg in st.session_state["display"]:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])
        if msg.get("trace"):
            with st.expander("Show working"):
                for step in msg["trace"]:
                    st.markdown(f"**{step['tool']}**  `{step['arguments']}`")
                    st.code(step["result"][:1500], language="json")


# ------------------------------------------------------------------ briefing
if make_brief:
    with st.spinner("Assembling the briefing..."):
        brief = leadership_briefing(dataset)
        md = briefing_to_markdown(brief)
    st.session_state["display"].append({"role": "assistant", "content": md})
    with st.chat_message("assistant"):
        st.markdown(md)
        st.download_button("Download as markdown", md,
                           file_name="leadership_update.md",
                           mime="text/markdown")


# ---------------------------------------------------------------------- input
prompt = st.chat_input("Ask about pipeline, revenue, sectors or delivery")
if "pending" in st.session_state:
    prompt = st.session_state.pop("pending")

if prompt:
    st.session_state["display"].append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    try:
        agent = get_agent()
    except LLMError as exc:
        st.error(str(exc))
        st.stop()

    with st.chat_message("assistant"):
        with st.spinner("Working through the boards..."):
            result = agent.ask(prompt, dataset,
                               history=st.session_state["history"])
        st.markdown(result.answer)

        if result.truncated:
            st.markdown(
                '<div class="caveat"><b>Partial answer.</b> This question needed '
                'more lookups than one turn allows. Ask a narrower version for a '
                'complete answer.</div>', unsafe_allow_html=True)

        if result.tool_trace:
            with st.expander("Show working"):
                for step in result.tool_trace:
                    st.markdown(f"**{step['tool']}**  `{step['arguments']}`")
                    st.code(step["result"][:1500], language="json")

    st.session_state["display"].append({
        "role": "assistant", "content": result.answer,
        "trace": result.tool_trace,
    })
    # Keep only the last few turns of real context: free tiers have token
    # budgets, and BI questions are rarely deeply anaphoric.
    st.session_state["history"].append(Turn(role="user", content=prompt))
    st.session_state["history"].append(Turn(role="assistant", content=result.answer))
    st.session_state["history"] = st.session_state["history"][-6:]
