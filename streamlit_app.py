import os
from datetime import datetime

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
import streamlit as st
from graph_rag.drilling_report import clean_report_text, report_language, wants_summary

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

try:
    from graph_rag.config import get_settings
    API_BASE_URL = f"http://localhost:{get_settings().api_port}"
except ImportError:
    API_BASE_URL = f"http://localhost:{os.getenv('API_PORT', '8002')}"

EXAMPLE_QUERIES = [
    "What drilling problems occurred with stuck pipe?",
    "What was the mud weight when drilling at depths over 2000m?",
    "Which wells had issues with mud losses?",
    "What bit types were used in well PZ-062?",
    "Show me reports about circulation problems",
]

st.set_page_config(
    page_title="Drilling Report Assistant",
    page_icon="🛢️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Design tokens — theme-friendly (no forced light backgrounds)
st.markdown("""
<style>
    :root {
        --dra-primary: #0d3b66;
        --dra-accent: #2563eb;
        --dra-muted: #64748b;
    }
    .dra-title {
        font-size: 1.75rem;
        font-weight: 700;
        margin-bottom: 0.15rem;
    }
    .dra-subtitle {
        color: var(--dra-muted);
        font-size: 0.95rem;
        margin-bottom: 1rem;
    }
    .source-card {
        border: 1px solid rgba(128, 128, 128, 0.35);
        border-left: 4px solid var(--dra-accent);
        border-radius: 8px;
        padding: 0.85rem 1rem;
        margin: 0.5rem 0 0.75rem 0;
    }
    .source-card .wellcode {
        font-weight: 600;
        color: var(--dra-accent);
    }
    .metric-strip {
        border: 1px solid rgba(128, 128, 128, 0.25);
        border-radius: 8px;
        padding: 0.5rem 0.25rem;
    }
[class*="st-key-drilling_report_fa_"] [data-testid="stMarkdownContainer"],
[class*="st-key-drilling_report_fa_"] summary {
    direction: rtl;
    text-align: right;
}
[class*="st-key-drilling_report_en_"] [data-testid="stMarkdownContainer"],
[class*="st-key-drilling_report_en_"] summary {
    direction: ltr;
    text-align: left;
}
</style>
""", unsafe_allow_html=True)


def _query_auth_headers() -> dict:
    """The API asks for QUERY_API_TOKEN on private-graph questions once it is set in .env."""
    token = os.getenv("QUERY_API_TOKEN", "").strip()
    return {"Authorization": f"Bearer {token}"} if token else {}


def _ingest_headers(session_id: str | None = None) -> dict:
    headers: dict = {}
    ingest_key = os.getenv("INGEST_API_KEY", "").strip()
    if ingest_key:
        headers["X-Ingest-Key"] = ingest_key
    if session_id:
        headers["X-Session-Id"] = session_id
    return headers


WORKSPACE_UPLOAD_KINDS = [
    ("wells", "Wells", "Well headers — upload first", "wells.csv"),
    ("reports", "Daily reports", "Summaries; embeddings generated for search", "reports.csv"),
    ("mud", "Mud properties", "Mud type and weight per well/date", "mud.csv"),
    ("bits", "Bit records", "Bit runs linked to daily reports", "bits.csv"),
    ("bittypes", "Bit types", "Bit type lookup table", "bittypes.csv"),
    ("formations", "Formations", "Formation tops / lithology", "formations.csv"),
    ("rigs", "Rigs", "Rig dimension nodes", "rigs.csv"),
    ("contractors", "Contractors", "Contractor dimension nodes", "contractors.csv"),
    ("areas", "Areas", "Area / field dimension nodes", "areas.csv"),
]


def init_session_state():
    defaults = {
        "messages": [],
        "pending_search": None,
        "selected_well": None,
        "nav_page": "Assistant",
        "workspace_session_id": None,
        "workspace_expires_at": None,
        "workspace_scope_chat": False,
        "workspace_messages": [],
        "workspace_pending_search": None,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def check_api_health() -> bool:
    try:
        return requests.get(f"{API_BASE_URL}/health", timeout=5).status_code == 200
    except Exception:
        return False


def _fetch_json(
    path: str,
    params: dict | None = None,
    timeout: int = 30,
    session_id: str | None = None,
) -> dict | None:
    try:
        response = requests.get(
            f"{API_BASE_URL}{path}",
            params=params or {},
            headers=_ingest_headers(session_id),
            timeout=timeout,
        )
        if response.status_code == 200:
            return response.json()
    except Exception:
        pass
    return None


@st.cache_data(ttl=300, show_spinner=False)
def fetch_well_codes(prefix: str = "", limit: int = 50, session_scope: str = "") -> list[str]:
    sid = session_scope or None
    data = _fetch_json("/wells", {"q": prefix, "limit": limit}, session_id=sid)
    if data and data.get("wells"):
        return data["wells"]
    try:
        from graph_rag.wells import search_well_codes
        return list(search_well_codes(prefix.strip().upper(), limit))
    except Exception:
        return []


@st.cache_data(ttl=300, show_spinner=False)
def fetch_well_profile(wellcode: str) -> dict | None:
    data = _fetch_json(
        f"/wells/{wellcode}/profile",
        {"recent_limit": 20},
        timeout=30,
    )
    if data:
        return data
    try:
        from graph_rag.well_profile import get_well_profile
        return get_well_profile(wellcode, recent_limit=20)
    except Exception:
        return None


@st.cache_data(ttl=600, show_spinner=False)
def fetch_wells_map(q: str = "", limit: int = 5000) -> list[dict]:
    data = _fetch_json("/wells/map", {"q": q, "limit": limit}, timeout=60)
    if data and data.get("wells") is not None:
        return data["wells"]
    try:
        from graph_rag.well_profile import get_wells_map
        return get_wells_map(q=q, limit=limit)
    except Exception:
        return []


def query_rag_api(
    question,
    wellcode=None,
    date_from=None,
    date_to=None,
    limit=10,
    answer_mode="simple",
    session_id: str | None = None,
):
    payload = {"question": question, "limit": limit, "answer_mode": answer_mode}
    if wellcode:
        payload["wellcode"] = wellcode
    if date_from:
        payload["date_from"] = date_from
    if date_to:
        payload["date_to"] = date_to

    timeout = 300 if answer_mode in ("llm", "hybrid") else 60
    headers = {"Content-Type": "application/json", **_ingest_headers(session_id), **_query_auth_headers()}
    try:
        response = requests.post(f"{API_BASE_URL}/query", json=payload, headers=headers, timeout=timeout)
        if response.status_code == 200:
            return response.json()
        if response.status_code == 410:
            detail = response.json().get("detail", "Your workspace has expired.")
            return {
                "answer": detail,
                "sources": [],
                "context_count": 0,
                "status": "error",
            }
        return {
            "answer": f"The server returned HTTP {response.status_code}. Try Quick search.",
            "sources": [],
            "context_count": 0,
            "status": "error",
        }
    except requests.exceptions.Timeout:
        return {
            "answer": "Request timed out. Deep analysis can take up to 3 minutes — try Quick search.",
            "sources": [],
            "context_count": 0,
            "status": "error",
        }
    except Exception as exc:
        return {
            "answer": f"Could not reach the API: {exc}",
            "sources": [],
            "context_count": 0,
            "status": "error",
        }


def mode_badge(mode_used: str) -> str:
    if mode_used == "drilling_engineer":
        return "مهندس حفاری"
    return {
        "simple": "Quick search",
        "hybrid": "Hybrid search",
        "llm": "Deep analysis",
        "llm_fallback_vector": "Deep analysis → Quick search fallback",
    }.get(mode_used, mode_used)


def has_semantic_scores(sources: list) -> bool:
    return bool(sources) and any(s.get("score", 0) < 0.99 for s in sources)


def render_score_badge(score: float):
    if score >= 0.99:
        st.caption("Graph match")
    elif score >= 0.85:
        st.success(f"{score:.3f} · Excellent")
    elif score >= 0.75:
        st.warning(f"{score:.3f} · Good")
    else:
        st.error(f"{score:.3f} · Fair")


def render_source_card(source: dict, index: int):
    wellcode = source.get("wellcode", "Unknown")
    date = source.get("date", "Unknown")
    score = source.get("score", 0)

    st.markdown(
        f'<div class="source-card">'
        f'<span class="wellcode">{wellcode}</span> · {date}'
        f"</div>",
        unsafe_allow_html=True,
    )
    c1, c2, c3 = st.columns(3)
    with c1:
        if source.get("depth"):
            st.caption(f"Depth: {source.get('depth')} m")
        if source.get("fromPoint") and source.get("toPoint"):
            st.caption(f"Interval: {source.get('fromPoint')}–{source.get('toPoint')} m")
    with c2:
        if source.get("rig"):
            st.caption(f"Rig: {source.get('rig')}")
        if source.get("contractor"):
            st.caption(f"Contractor: {source.get('contractor')}")
    with c3:
        render_score_badge(score)

    meta = []
    if source.get("mudType"):
        meta.append(f"Mud: {source.get('mudType')}")
    if source.get("bitType"):
        meta.append(f"Bit: {source.get('bitType')}")
    if meta:
        st.caption(" · ".join(meta))

    st.markdown(source.get("summary", "No summary available"))


def render_assistant_results(results: dict, key_prefix: str = "latest", compact: bool = False):
    sources = results.get("sources", [])
    answer_text = results.get("answer", "No answer available")
    mode_used = results.get("answer_mode_used", "simple")
    status = results.get("status", "success")
    total = results.get("context_count", 0)

    if mode_used == "drilling_engineer":
        language = results.get("language") or report_language(answer_text)
        persian = language == "fa"
        with st.container(key=f"drilling_report_{language}_{key_prefix}"):
            st.markdown(clean_report_text(answer_text))
            if status != "success":
                return
            st.caption(
                f"مهندس حفاری · {total:,} روز دارای رکورد"
                if persian else f"Drilling Engineer · {total:,} days with records"
            )
            if sources and not compact:
                label = "رکوردها بر اساس روز" if persian else "Records by day"
                with st.expander(f"{label} ({len(sources)})"):
                    for source in sources:
                        day = source.get("display_date") or source.get("date", "")
                        st.markdown(f"**{day}** — {clean_report_text(source.get('summary', ''))}")
        return

    st.markdown(answer_text)
    st.caption(f"{mode_badge(mode_used)} · {total:,} matched · showing {len(sources)}")

    if status in ("error", "selection_required"):
        return
    if status == "no_results" or not sources:
        st.warning("No source documents found. Try Quick search or rephrase your question.")
        return

    if compact:
        st.caption(f"{len(sources)} source documents — expand the latest reply for full detail.")
        return

    m1, m2, m3 = st.columns(3)
    with m1:
        st.markdown('<div class="metric-strip">', unsafe_allow_html=True)
        st.metric("Matched", total)
        st.markdown("</div>", unsafe_allow_html=True)
    with m2:
        st.markdown('<div class="metric-strip">', unsafe_allow_html=True)
        st.metric("Shown", len(sources))
        st.markdown("</div>", unsafe_allow_html=True)
    with m3:
        st.markdown('<div class="metric-strip">', unsafe_allow_html=True)
        if has_semantic_scores(sources):
            avg = sum(s.get("score", 0) for s in sources) / len(sources)
            st.metric("Avg relevance", f"{avg:.3f}")
        else:
            st.metric("Type", "Graph")
        st.markdown("</div>", unsafe_allow_html=True)

    with st.expander(f"Source documents ({len(sources)})", expanded=True, key=f"{key_prefix}_sources"):
        show_charts = has_semantic_scores(sources)
        tab_labels = ["List", "Charts", "Table"] if show_charts else ["List", "Table"]
        tabs = st.tabs(tab_labels)

        with tabs[0]:
            for i, source in enumerate(sources, 1):
                with st.expander(
                    f"#{i} {source.get('wellcode', '?')} · {source.get('date', '?')}",
                    expanded=(i == 1),
                    key=f"{key_prefix}_src_{i}",
                ):
                    render_source_card(source, i)

        if show_charts:
            with tabs[1]:
                df = pd.DataFrame([
                    {"Well": s.get("wellcode"), "Score": s.get("score", 0), "Date": s.get("date")}
                    for s in sources
                ])
                fig = px.bar(df, x="Well", y="Score", color="Score", color_continuous_scale="RdYlGn")
                fig.update_layout(xaxis_tickangle=-45, height=360, showlegend=False)
                st.plotly_chart(fig, width="stretch", key=f"{key_prefix}_chart")

        table_tab = tabs[2] if show_charts else tabs[1]
        with table_tab:
            rows = [
                {
                    "Rank": i,
                    "Well": s.get("wellcode"),
                    "Date": s.get("date"),
                    "Score": s.get("score"),
                    "Depth": s.get("depth"),
                    "Summary": s.get("summary"),
                }
                for i, s in enumerate(sources, 1)
            ]
            st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
            st.download_button(
                "Download CSV",
                data=pd.DataFrame(rows).to_csv(index=False),
                file_name=f"reports_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                mime="text/csv",
                width="stretch",
                key=f"{key_prefix}_csv",
            )


def run_search(question: str, wellcode, date_from, date_to, limit, answer_mode, session_id=None) -> dict:
    date_from_str = date_from.strftime("%Y-%m-%d") if date_from else None
    date_to_str = date_to.strftime("%Y-%m-%d") if date_to else None
    spinner = (
        "Deep analysis running (first query may load the model ~30s)…"
        if answer_mode == "llm"
        else "Hybrid search running…"
        if answer_mode == "hybrid"
        else "در حال تهیه گزارش مهندسی حفاری…"
        if answer_mode == "drilling_engineer"
        else "Searching…"
    )
    with st.spinner(spinner):
        return query_rag_api(
            question=question,
            wellcode=wellcode or None,
            date_from=date_from_str,
            date_to=date_to_str,
            limit=limit,
            answer_mode=answer_mode,
            session_id=session_id,
        )


def submit_question(question: str, wellcode, date_from, date_to, limit, answer_mode, session_id=None):
    question = question.strip()
    if not question:
        return
    st.session_state.messages.append({"role": "user", "content": question})
    results = run_search(question, wellcode, date_from, date_to, limit, answer_mode, session_id=session_id)
    reply = {"role": "assistant", "content": results.get("answer", ""), "results": results}
    sources = results.get("sources") or []
    if (results.get("answer_mode_used") == "drilling_engineer"
            and results.get("status") == "success" and wants_summary(question)
            and sources and sources[0].get("wellcode")):
        language = results.get("language") or report_language(question)
        reply["follow_up"] = {
            "question": ("گزارش کامل مهندسی حفاری را بده" if language == "fa"
                         else "Show the full drilling engineering report"),
            "wellcode": sources[0]["wellcode"],
            "date_from": date_from,
            "date_to": date_to,
            "limit": limit,
            "session_id": session_id,
        }
    st.session_state.messages.append(reply)
    if session_id and results.get("status") == "error" and "expired" in (results.get("answer") or "").lower():
        st.session_state.workspace_session_id = None
        st.session_state.workspace_expires_at = None
        st.session_state.workspace_scope_chat = False


def render_well_picker(session_scope: str = "") -> str | None:
    """Typeahead well code picker."""
    typed = st.text_input(
        "Well code",
        placeholder="Type e.g. PZ — then pick from list",
        key="well_typeahead_input",
    )

    if len((typed or "").strip()) >= 1:
        matches = fetch_well_codes(typed.strip().upper(), limit=30, session_scope=session_scope)
        if matches:
            selected = st.selectbox(
                "Matching wells",
                options=["— Any well —"] + matches,
                key="well_select",
            )
            if selected and selected != "— Any well —":
                return selected
        elif len(typed.strip()) >= 3:
            st.caption("No wells match — using typed value as filter.")
            return typed.strip().upper()
    return None


def render_well_explorer_page(wellcode: str | None):
    st.subheader("Well explorer")
    st.caption("Profile, timeline, and bit/mud summary for a single well.")

    well = wellcode
    if not well:
        st.info("Pick a well in the sidebar to view its profile.")
        return

    profile = fetch_well_profile(well)
    if not profile:
        st.error(f"Well **{well}** not found in the graph.")
        return

    st.session_state.selected_well = well

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Reports", profile.get("reportCount", 0))
    c2.metric("Rig", profile.get("rig") or "—")
    c3.metric("Area", profile.get("area") or profile.get("location") or "—")
    c4.metric("Span", f"{profile.get('firstReport', '?')} → {profile.get('lastReport', '?')}")

    if profile.get("contractor"):
        st.caption(f"Contractor: {profile['contractor']}")

    m1, m2 = st.columns(2)
    with m1:
        st.markdown("**Bit types used**")
        bits = profile.get("bitTypes") or []
        st.write(", ".join(bits) if bits else "No bit records linked.")
    with m2:
        st.markdown("**Mud types used**")
        muds = profile.get("mudTypes") or []
        st.write(", ".join(muds) if muds else "No mud records linked.")

    if profile.get("xutm") and profile.get("yutm"):
        st.caption(f"Coordinates (UTM): {profile['xutm']}, {profile['yutm']}")

    st.markdown("**Recent daily reports**")
    reports = profile.get("recentReports") or []
    if reports:
        st.dataframe(
            pd.DataFrame([
                {
                    "Date": r.get("date"),
                    "Depth (m)": r.get("depth"),
                    "Interval": f"{r.get('fromPoint')}–{r.get('toPoint')}"
                    if r.get("fromPoint") else None,
                    "Summary": (r.get("summary") or "")[:200],
                }
                for r in reports
            ]),
            width="stretch",
            hide_index=True,
        )
    else:
        st.caption("No reports on file.")

    if st.button("Ask about this well", key="ask_well_btn", width="stretch"):
        st.session_state.pending_search = f"Summarize drilling activity for well {well}"
        st.session_state.nav_page = "Assistant"
        st.rerun()


def submit_report_to_api(payload: dict) -> dict:
    headers = {"Content-Type": "application/json"}
    ingest_key = os.getenv("INGEST_API_KEY", "").strip()
    if ingest_key:
        headers["X-Ingest-Key"] = ingest_key
    try:
        response = requests.post(
            f"{API_BASE_URL}/ingest/report",
            json=payload,
            headers=headers,
            timeout=120,
        )
        if response.status_code == 200:
            return response.json()
        return {"status": "error", "message": response.text}
    except Exception as exc:
        pass
    try:
        from graph_rag.ingest_models import IngestSubmission
        from graph_rag.ingest_service import ingest_submission
        result = ingest_submission(IngestSubmission.model_validate(payload))
        return result.model_dump()
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


def _admin_headers() -> dict:
    headers = {"Content-Type": "application/json"}
    admin_key = os.getenv("ADMIN_API_KEY", "").strip()
    if admin_key:
        headers["X-Admin-Key"] = admin_key
    return headers


@st.fragment(run_every=5)
def render_drilling3_sync():
    headers = {**_admin_headers(), "X-Drilling3-Sync": "local-app"}
    url = f"{API_BASE_URL}/drilling3/sync"
    try:
        response = requests.get(url, headers=headers, timeout=4)
        response.raise_for_status()
        status = response.json()
    except (requests.RequestException, ValueError):
        return
    if not status.get("available"):
        return

    st.divider()
    st.markdown("**همگام‌سازی Drilling3**")
    st.caption("هر روز ساعت ۷:۰۰ صبح به وقت تهران")
    last_run = status.get("last_sync_at")
    if last_run and last_run != st.session_state.get("drilling3_last_sync_at"):
        if st.session_state.get("drilling3_last_sync_at"):
            fetch_well_codes.clear()
            fetch_well_profile.clear()
            fetch_wells_map.clear()
        st.session_state.drilling3_last_sync_at = last_run

    running = status.get("running", False)
    if st.button("همگام‌سازی دستی", key="drilling3_sync_now", disabled=running, width="stretch"):
        try:
            response = requests.post(url, headers=headers, timeout=5)
            response.raise_for_status()
            running = bool(response.json().get("running"))
        except (requests.RequestException, ValueError):
            st.error("شروع همگام‌سازی انجام نشد.")
    if running:
        st.info("همگام‌سازی در حال اجراست.")
    elif status.get("error"):
        st.error("همگام‌سازی انجام نشد. برای تلاش دوباره دکمه را بزنید.")
    if last_run:
        from zoneinfo import ZoneInfo

        synced = datetime.fromisoformat(last_run).astimezone(ZoneInfo("Asia/Tehran"))
        st.caption(f"آخرین همگام‌سازی موفق: {synced:%Y-%m-%d %H:%M} · {status['report_days']:,} روز گزارش")
    else:
        st.caption("هنوز همگام‌سازی موفقی ثبت نشده است.")


@st.cache_data(ttl=120, show_spinner=False)
def fetch_object_schema() -> dict:
    data = _fetch_json("/schema/objects")
    if data and data.get("objects") is not None:
        return data["objects"]
    try:
        from graph_rag.object_schema import registry_as_dict
        return registry_as_dict()
    except Exception:
        return {}


def api_list_objects(label: str, search: str = "", limit: int = 200) -> list[dict]:
    data = _fetch_json(f"/objects/{label}", {"search": search, "limit": limit})
    if data and data.get("objects") is not None:
        return data["objects"]
    return []


def api_create_object(payload: dict) -> dict:
    try:
        r = requests.post(f"{API_BASE_URL}/objects", json=payload, headers=_admin_headers(), timeout=120)
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else {"status": "error", "message": r.text}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


def api_update_object(label: str, key: dict, properties: dict, allow_ddr_edit: bool = False) -> dict:
    body = {"key": key, "properties": properties, "allowDdrEdit": allow_ddr_edit}
    try:
        r = requests.patch(f"{API_BASE_URL}/objects/{label}", json=body, headers=_admin_headers(), timeout=120)
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else {"status": "error", "message": r.text}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


def api_delete_object(label: str, key: dict, allow_ddr_edit: bool = False) -> dict:
    body = {"key": key, "properties": {}, "allowDdrEdit": allow_ddr_edit}
    try:
        r = requests.delete(f"{API_BASE_URL}/objects/{label}", json=body, headers=_admin_headers(), timeout=60)
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else {"status": "error", "message": r.text}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


def api_link_object(label: str, key: dict, rel_type: str, target_label: str, target_key: dict) -> dict:
    body = {"key": key, "link": {"relType": rel_type, "targetLabel": target_label, "targetKey": target_key}}
    try:
        r = requests.post(f"{API_BASE_URL}/objects/{label}/link", json=body, headers=_admin_headers(), timeout=60)
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else {"status": "error", "message": r.text}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


def api_import_objects_csv(label: str, filename: str, content: bytes) -> dict:
    headers = {}
    admin_key = os.getenv("ADMIN_API_KEY", "").strip()
    if admin_key:
        headers["X-Admin-Key"] = admin_key
    try:
        r = requests.post(
            f"{API_BASE_URL}/objects/{label}/import",
            files={"file": (filename, content, "text/csv")},
            headers=headers,
            timeout=1800,
        )
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else {"status": "error", "message": r.text}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


def fetch_object_csv_template(label: str) -> str:
    try:
        r = requests.get(f"{API_BASE_URL}/templates/objects/{label}.csv", timeout=30)
        if r.status_code == 200:
            return r.text
    except Exception:
        pass
    try:
        from graph_rag.object_csv import csv_template
        return csv_template(label)
    except Exception:
        return ""


def _build_create_link(target_label: str, rel_type: str, target_value, target_date=None):
    """Build a link payload for object creation. Returns (link, error)."""
    val = (target_value or "").strip()
    if not val:
        return None, f"A target {target_label} is required — every object must be linked."
    if target_label == "Well":
        target_key = {"wellcode": val.upper()}
    elif target_label == "DailyReport":
        date_val = (target_date or "").strip()[:10]
        if len(date_val) != 10 or date_val[4] != "-" or date_val[7] != "-":
            return None, "DailyReport link needs a date as YYYY-MM-DD."
        target_key = {"wellcode": val.upper(), "date": date_val}
    else:
        target_key = {"id": val}
    return {"relType": rel_type, "targetLabel": target_label, "targetKey": target_key}, None


def _object_input_widget(prop: dict, key_prefix: str, current=None):
    name, ptype = prop["name"], prop["type"]
    label = name + (" *" if prop.get("required") else "")
    wkey = f"{key_prefix}_{name}"
    if ptype in ("float", "int"):
        val = st.number_input(label, value=float(current) if current not in (None, "") else 0.0,
                              step=1.0, key=wkey, format="%.4f" if ptype == "float" else "%d")
        return val if val != 0.0 else None
    if ptype == "bool":
        return st.checkbox(label, value=bool(current), key=wkey)
    if ptype == "date":
        from datetime import date as _date
        val = st.date_input(label, value=None, key=wkey)
        return val.isoformat() if val else None
    if name in ("text", "notes") or ptype == "datetime":
        return st.text_area(label, value=str(current or ""), key=wkey) or None
    return st.text_input(label, value=str(current or ""), key=wkey) or None


def render_object_editor_page():
    st.subheader("Graph editor")
    st.caption("Add and edit custom objects (Formation, Lesson, Event, Document, …) in the private graph.")

    schema = fetch_object_schema()
    if not schema:
        st.error("Could not load the object registry. Is the API running?")
        return

    labels = list(schema.keys())
    label = st.selectbox("Object type", options=labels, key="obj_type_select")
    spec = schema[label]
    id_key = spec["idKey"]
    st.caption(spec.get("description", ""))

    tab_browse, tab_create, tab_import, tab_link, tab_ddr = st.tabs(
        ["Browse / Edit", "Create", "Import CSV", "Link", "Edit DDR node (guarded)"]
    )

    with tab_create:
        rels = spec.get("relationships", [])
        if not rels:
            st.warning(f"{label} has no relationship rules, so it cannot be created "
                       "(every object must link to an existing node).")
        else:
            with st.form(f"create_{label}", clear_on_submit=True):
                st.markdown(f"**New {label}**")
                props = {}
                for p in spec["properties"]:
                    props[p["name"]] = _object_input_widget(p, f"create_{label}")

                st.markdown("**Required link** — attach this object to an existing node")
                rel_labels = [f"{r['type']} → {r['targetLabel']}" for r in rels]
                rel_choice = st.selectbox("Relationship *", options=rel_labels, key=f"create_rel_{label}")
                rule = rels[rel_labels.index(rel_choice)]
                target_label = rule["targetLabel"]
                if target_label == "Well":
                    tgt_wellcode = st.text_input("Target Well code *", key=f"create_link_wc_{label}")
                    tgt_date = None
                elif target_label == "DailyReport":
                    tgt_wellcode = st.text_input("Target DailyReport well code *", key=f"create_link_drwc_{label}")
                    tgt_date = st.text_input("Target DailyReport date * (YYYY-MM-DD)", key=f"create_link_drd_{label}")
                else:
                    tgt_wellcode = st.text_input(f"Target {target_label} id *", key=f"create_link_id_{label}")
                    tgt_date = None

                if st.form_submit_button("Create", width="stretch"):
                    clean = {k: v for k, v in props.items() if v is not None and v != ""}
                    link, link_err = _build_create_link(target_label, rule["type"], tgt_wellcode, tgt_date)
                    if link_err:
                        st.error(link_err)
                    else:
                        result = api_create_object({"label": label, "properties": clean, "links": [link]})
                        if result.get("detail") or result.get("status") == "error":
                            st.error(result.get("detail") or result.get("message"))
                        else:
                            st.success(f"Created {label} {result.get(id_key, '')} and linked to {target_label}.")
                            st.cache_data.clear()

    with tab_import:
        st.markdown(f"**Bulk import {label} from CSV or Excel**")
        st.caption(
            "Columns match registry property names (case-insensitive). "
            + (
                "Formation uses DDR headers: `WellCode`, `fDate`, `Serial`, `DepthPoint`, "
                "`FormationCode`, `FormationName`, `LithologyName` — WellCode/fDate auto-link."
                if label == "Formation"
                else "Each row **must** include a link column: `linkWellcode`, or "
                "`linkReportWellcode` + `linkReportDate`, or `linkEventId`."
            )
        )
        template = fetch_object_csv_template(label)
        if template:
            st.download_button(
                f"Download {label} template",
                data=template,
                file_name=f"{label.lower()}.csv",
                mime="text/csv",
                key=f"dl_tpl_{label}",
            )
        uploaded = st.file_uploader(
            "Choose CSV or Excel",
            type=["csv", "xlsx", "xls"],
            key=f"csv_upload_{label}",
        )
        if uploaded is not None:
            preview = pd.read_csv(uploaded) if uploaded.name.lower().endswith(".csv") else pd.read_excel(uploaded)
            st.dataframe(preview.head(10), width="stretch", hide_index=True)
            uploaded.seek(0)
            if st.button("Import into graph", key=f"csv_import_btn_{label}", width="stretch"):
                spinner = (
                    "Importing formation rows (no embeddings — graph links only)…"
                    if label == "Formation"
                    else "Importing rows (embeddings generated for Lesson/Event/Document text)…"
                )
                with st.spinner(spinner):
                    result = api_import_objects_csv(label, uploaded.name, uploaded.getvalue())
                if result.get("detail"):
                    st.error(result["detail"])
                elif result.get("status") == "error":
                    st.error(result.get("message", "Import failed"))
                else:
                    st.success(
                        f"Created **{result.get('created', 0)}** / {result.get('totalRows', 0)} "
                        f"{label} object(s)."
                    )
                    if result.get("errors"):
                        st.warning(f"{result.get('failed', 0)} row(s) failed:")
                        st.dataframe(pd.DataFrame(result["errors"]), width="stretch", hide_index=True)
                    st.cache_data.clear()

    with tab_browse:
        search = st.text_input("Search", key=f"search_{label}")
        objects = api_list_objects(label, search=search)
        if not objects:
            st.info(f"No {label} objects yet.")
        else:
            st.dataframe(pd.DataFrame(objects), width="stretch", hide_index=True)
            ids = [str(o.get(id_key, "")) for o in objects if o.get(id_key) is not None]
            chosen = st.selectbox("Edit object", options=["—"] + ids, key=f"edit_sel_{label}")
            if chosen and chosen != "—":
                current = next((o for o in objects if str(o.get(id_key)) == chosen), {})
                with st.form(f"edit_{label}_{chosen}"):
                    st.markdown(f"**Edit {label} {chosen}**")
                    updates = {}
                    for p in spec["properties"]:
                        if p["name"] == id_key:
                            continue
                        updates[p["name"]] = _object_input_widget(
                            p, f"edit_{label}_{chosen}", current.get(p["name"])
                        )
                    c1, c2 = st.columns(2)
                    save = c1.form_submit_button("Save changes", width="stretch")
                    delete = c2.form_submit_button("Delete", width="stretch")
                if save:
                    clean = {k: v for k, v in updates.items() if v is not None and v != ""}
                    res = api_update_object(label, {id_key: chosen}, clean)
                    st.error(res.get("detail")) if res.get("detail") else st.success("Saved.")
                    st.cache_data.clear()
                if delete:
                    res = api_delete_object(label, {id_key: chosen})
                    st.error(res.get("detail")) if res.get("detail") else st.success("Deleted.")
                    st.cache_data.clear()

    with tab_link:
        st.markdown("**Attach this object to an existing node**")
        rels = spec.get("relationships", [])
        if not rels:
            st.info("This object type has no relationship rules.")
        else:
            obj_id = st.text_input(f"{label} {id_key}", key=f"link_src_{label}")
            rel_labels = [f"{r['type']} → {r['targetLabel']}" for r in rels]
            choice = st.selectbox("Relationship", options=rel_labels, key=f"link_rel_{label}")
            rule = rels[rel_labels.index(choice)] if choice else None
            target_id = st.text_input(f"Target {rule['targetLabel']} id" if rule else "Target id",
                                      key=f"link_tgt_{label}")
            if st.button("Create link", key=f"link_btn_{label}", width="stretch") and rule and obj_id and target_id:
                tgt_key_name = "wellcode" if rule["targetLabel"] == "Well" else "id"
                res = api_link_object(label, {id_key: obj_id}, rule["type"], rule["targetLabel"],
                                      {tgt_key_name: target_id})
                st.error(res.get("detail")) if res.get("detail") else st.success("Linked.")

    with tab_ddr:
        st.warning(
            "Guarded edit of DDR-derived nodes. Requires ALLOW_DDR_EDIT=true on the API. "
            "Original values are preserved in the audit log."
        )
        ddr_label = st.selectbox("DDR label", ["Well", "DailyReport", "MudProperties", "BitRecord"],
                                 key="ddr_label")
        st.caption("Match key, e.g. Well → wellcode; DailyReport → wellcode + date.")
        match_json = st.text_input("Match key (JSON)", value='{"wellcode": "GS-004"}', key="ddr_match")
        props_json = st.text_area("Properties to set (JSON)", value='{"location": "North Field"}', key="ddr_props")
        if st.button("Apply guarded edit", key="ddr_apply", width="stretch"):
            import json as _json
            try:
                key = _json.loads(match_json)
                props = _json.loads(props_json)
            except Exception as exc:
                st.error(f"Invalid JSON: {exc}")
            else:
                res = api_update_object(ddr_label, key, props, allow_ddr_edit=True)
                if res.get("detail"):
                    st.error(res["detail"])
                else:
                    st.success("DDR node updated (audited).")


def render_submit_page():
    st.subheader("Submit drilling data")
    st.caption(
        "Add wells and daily reports to the graph. Data is embedded automatically and becomes searchable in the Assistant. "
        f"For your company website, embed `{API_BASE_URL}/submit` in an iframe."
    )

    with st.form("submit_drilling_data", clear_on_submit=True):
        st.markdown("**Well**")
        wc = st.text_input("Well code *", placeholder="DEMO-001")
        c1, c2 = st.columns(2)
        with c1:
            rig = st.text_input("Rig")
            area = st.text_input("Area")
        with c2:
            contractor = st.text_input("Contractor")
            location = st.text_input("Location")

        st.markdown("**Daily report**")
        report_date = st.date_input("Date *", value=None)
        summary = st.text_area(
            "Report summary *",
            placeholder="Drilling operations, mud weight, problems, bit changes…",
            height=140,
        )
        d1, d2 = st.columns(2)
        with d1:
            from_pt = st.number_input("From depth (m)", min_value=0.0, value=0.0, step=1.0, format="%.1f")
            mud_type = st.text_input("Mud type")
        with d2:
            to_pt = st.number_input("To depth (m)", min_value=0.0, value=0.0, step=1.0, format="%.1f")
            bit_type = st.text_input("Bit type", placeholder="PDC, Roller cone…")

        submitted = st.form_submit_button("Save to graph database", width="stretch")

    if submitted:
        wellcode = (wc or "").strip().upper()
        if not wellcode or not report_date or not (summary or "").strip():
            st.error("Well code, date, and summary are required.")
            return
        if len(summary.strip()) < 10:
            st.error("Summary must be at least 10 characters for search quality.")
            return

        payload = {
            "well": {
                "wellcode": wellcode,
                "rig": rig or None,
                "contractor": contractor or None,
                "area": area or None,
                "location": location or None,
            },
            "report": {
                "wellcode": wellcode,
                "date": report_date.isoformat(),
                "summary": summary.strip(),
                "fromPoint": from_pt if from_pt > 0 else None,
                "toPoint": to_pt if to_pt > 0 else None,
                "mudTypeName": mud_type or None,
                "bitType": bit_type or None,
            },
            "generate_embedding": True,
        }
        with st.spinner("Saving and generating embedding…"):
            result = submit_report_to_api(payload)
        if result.get("status") == "error":
            st.error(result.get("message", "Submission failed"))
        else:
            st.success(
                f"Saved **{result.get('wellcode', wellcode)}** — "
                f"{result.get('embeddings_generated', 0)} embedding(s) generated. "
                "Try searching in the Assistant."
            )


def fetch_workspace_template(filename: str) -> str:
    try:
        r = requests.get(f"{API_BASE_URL}/templates/{filename}", timeout=30)
        if r.status_code == 200:
            return r.text
    except Exception:
        pass
    try:
        from graph_rag.file_ingest import all_templates
        return all_templates().get(filename, "")
    except Exception:
        return ""


def api_workspace_start() -> dict | None:
    try:
        r = requests.post(f"{API_BASE_URL}/session/start", headers=_ingest_headers(), timeout=30)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    try:
        from graph_rag.session_service import start_session
        session = start_session()
        meta = session.meta()
        return {
            "sessionId": meta.session_id,
            "expiresAt": meta.expires_at,
            "ttlMinutes": max(1, int((session.expires_at - session.created_at).total_seconds() // 60)),
        }
    except Exception:
        return None


def api_workspace_upload(session_id: str, kind: str, filename: str, content: bytes) -> dict:
    try:
        r = requests.post(
            f"{API_BASE_URL}/session/{session_id}/upload",
            params={"kind": kind},
            files={"file": (filename, content)},
            headers=_ingest_headers(session_id),
            timeout=600,
        )
        if r.headers.get("content-type", "").startswith("application/json"):
            return r.json()
        return {"status": "error", "message": r.text}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


def api_workspace_graph(session_id: str) -> dict | None:
    data = _fetch_json(f"/session/{session_id}/graph", timeout=60)
    if data:
        return data
    try:
        from graph_rag.session_service import get_session_graph
        return get_session_graph(session_id)
    except Exception:
        return None


def api_workspace_preview(session_id: str) -> dict | None:
    try:
        r = requests.get(
            f"{API_BASE_URL}/session/{session_id}/preview",
            headers=_ingest_headers(session_id),
            timeout=30,
        )
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return None


def api_workspace_load_sample(session_id: str, name: str = "usa") -> dict:
    try:
        r = requests.post(
            f"{API_BASE_URL}/session/{session_id}/load-sample",
            params={"name": name},
            headers=_ingest_headers(session_id),
            timeout=600,
        )
        if r.headers.get("content-type", "").startswith("application/json"):
            return r.json()
        return {"status": "error", "message": r.text}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


def api_workspace_ingest(session_id: str, payload: dict) -> dict:
    try:
        r = requests.post(
            f"{API_BASE_URL}/session/{session_id}/ingest",
            json=payload,
            headers={**_ingest_headers(session_id), "Content-Type": "application/json"},
            timeout=120,
        )
        if r.headers.get("content-type", "").startswith("application/json"):
            return r.json()
        return {"status": "error", "message": r.text}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


def api_workspace_end(session_id: str) -> dict:
    try:
        r = requests.post(
            f"{API_BASE_URL}/session/{session_id}/end",
            headers=_ingest_headers(session_id),
            timeout=60,
        )
        if r.headers.get("content-type", "").startswith("application/json"):
            return r.json()
        return {"status": "error", "message": r.text}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


def fetch_samples() -> list[dict]:
    data = _fetch_json("/samples")
    if data and data.get("samples"):
        return data["samples"]
    try:
        from graph_rag.sample_data import list_samples
        return list_samples()
    except Exception:
        return []


def _active_workspace_id() -> str | None:
    sid = st.session_state.get("workspace_session_id")
    if not sid:
        return None
    if st.session_state.get("workspace_scope_chat"):
        return sid
    return None


def render_workspace_graph_summary(graph: dict | None):
    if not graph:
        st.info("Upload data to build your graph.")
        return
    counts = graph.get("labelCounts") or {}
    if counts:
        cols = st.columns(min(len(counts), 5))
        for idx, (label, count) in enumerate(sorted(counts.items())):
            cols[idx % len(cols)].metric(label, count)
    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    st.caption(f"{len(nodes)} nodes · {len(edges)} edges shown" + (" (truncated)" if graph.get("truncated") else ""))
    if nodes:
        with st.expander("Nodes preview", expanded=False):
            st.dataframe(
                pd.DataFrame([{"Type": n.get("label"), "Caption": n.get("caption")} for n in nodes[:100]]),
                width="stretch",
                hide_index=True,
            )
    if edges:
        with st.expander("Relationships preview", expanded=False):
            st.dataframe(
                pd.DataFrame([{"Type": e.get("type")} for e in edges[:100]]),
                width="stretch",
                hide_index=True,
            )


def render_graph_workspace_page():
    st.subheader("Build graph from CSV")
    st.caption(
        "Create an isolated knowledge graph from your own files — same workflow as the public demo, "
        "but inside the private Streamlit app. Data is scoped to your workspace and deleted when you end the session."
    )

    sid = st.session_state.workspace_session_id

    if not sid:
        st.markdown("**Step 1 — Start a workspace**")
        st.info(
            "Your uploads become a temporary graph slice in Neo4j. Chat can be limited to this workspace "
            "via the sidebar toggle **Search my workspace only**."
        )
        if st.button("Start new workspace", type="primary", key="ws_start"):
            data = api_workspace_start()
            if not data or not data.get("sessionId"):
                st.error("Could not start a workspace. Is the API running?")
            else:
                st.session_state.workspace_session_id = data["sessionId"]
                st.session_state.workspace_expires_at = data.get("expiresAt")
                st.session_state.workspace_scope_chat = True
                st.session_state.workspace_messages = []
                st.success(f"Workspace **{data['sessionId'][:10]}…** created.")
                st.rerun()
        return

    expires = st.session_state.workspace_expires_at or "—"
    st.success(f"Workspace `{sid[:12]}…` · expires {expires[:19] if len(str(expires)) > 10 else expires}")

    tab_upload, tab_graph, tab_reports, tab_chat, tab_manage = st.tabs(
        ["Upload CSV", "Graph", "Reports grid", "Chat", "Manage"]
    )

    with tab_upload:
        samples = fetch_samples()
        if samples:
            st.markdown("**Try a sample dataset**")
            for sample in samples:
                c1, c2 = st.columns([4, 1])
                with c1:
                    st.markdown(f"**{sample.get('title', sample.get('id'))}** — {sample.get('description', '')}")
                with c2:
                    if st.button("Load", key=f"ws_sample_{sample.get('id')}"):
                        with st.spinner("Loading sample…"):
                            result = api_workspace_load_sample(sid, sample.get("id", "usa"))
                        if result.get("detail"):
                            st.error(result["detail"])
                        elif result.get("status") == "error":
                            st.error(result.get("message", "Load failed"))
                        else:
                            st.success(result.get("message", "Sample loaded."))
                            st.rerun()

        st.divider()
        st.markdown(
            "**Upload your files** — recommended order: Wells → Daily reports → Mud / Bits → Formations"
        )

        for kind, title, hint, template_name in WORKSPACE_UPLOAD_KINDS:
            with st.expander(f"{title} (`{kind}`)", expanded=(kind in ("wells", "reports"))):
                st.caption(hint)
                template = fetch_workspace_template(template_name)
                if template:
                    st.download_button(
                        f"Download {template_name} template",
                        data=template,
                        file_name=template_name,
                        mime="text/csv",
                        key=f"ws_tpl_{kind}",
                    )
                uploaded = st.file_uploader(
                    f"Choose CSV or Excel for {title}",
                    type=["csv", "xlsx", "xls"],
                    key=f"ws_upload_{kind}",
                )
                if uploaded is not None and st.button(f"Import {title}", key=f"ws_import_{kind}"):
                    with st.spinner(f"Importing {title}…"):
                        result = api_workspace_upload(sid, kind, uploaded.name, uploaded.getvalue())
                    if result.get("detail"):
                        st.error(result["detail"])
                    elif result.get("status") == "error":
                        st.error(result.get("message", "Upload failed"))
                    else:
                        msg = result.get("result", {}).get("message") or result.get("message", "Imported.")
                        st.success(msg)
                        st.rerun()

        with st.expander("Quick add — single well + daily report (no file)"):
            with st.form("ws_quick_add", clear_on_submit=True):
                wc = st.text_input("Well code *", placeholder="MY-WELL-01")
                report_date = st.date_input("Date *", value=None)
                summary = st.text_area("Summary *", height=100)
                c1, c2 = st.columns(2)
                with c1:
                    rig = st.text_input("Rig")
                    mud = st.text_input("Mud type")
                with c2:
                    area = st.text_input("Area")
                    bit = st.text_input("Bit type")
                if st.form_submit_button("Add to graph"):
                    wellcode = (wc or "").strip().upper()
                    if not wellcode or not report_date or len((summary or "").strip()) < 10:
                        st.error("Well code, date, and summary (10+ chars) are required.")
                    else:
                        payload = {
                            "well": {"wellcode": wellcode, "rig": rig or None, "area": area or None},
                            "report": {
                                "wellcode": wellcode,
                                "date": report_date.isoformat(),
                                "summary": summary.strip(),
                                "mudTypeName": mud or None,
                                "bitType": bit or None,
                            },
                            "generate_embedding": True,
                        }
                        with st.spinner("Saving…"):
                            result = api_workspace_ingest(sid, payload)
                        if result.get("detail"):
                            st.error(result["detail"])
                        else:
                            st.success(f"Added report for **{wellcode}**.")
                            st.rerun()

    with tab_graph:
        render_workspace_graph_summary(api_workspace_graph(sid))

    with tab_reports:
        preview = api_workspace_preview(sid)
        items = (preview or {}).get("items") or []
        if not items:
            st.info("No daily reports yet. Upload a reports CSV or use Quick add.")
        else:
            st.dataframe(
                pd.DataFrame(items),
                width="stretch",
                hide_index=True,
            )

    with tab_chat:
        st.caption("Questions are scoped to this workspace only.")
        ws_mode = st.selectbox(
            "Search mode",
            options=["hybrid", "simple", "llm"],
            format_func=lambda m: {"hybrid": "Hybrid (recommended)", "simple": "Quick search", "llm": "Deep analysis"}[m],
            key="ws_chat_mode",
        )
        for idx, message in enumerate(st.session_state.workspace_messages):
            with st.chat_message(message["role"]):
                if message["role"] == "assistant" and message.get("results"):
                    render_assistant_results(message["results"], key_prefix=f"ws_{idx}", compact=False)
                else:
                    st.markdown(message["content"])

        if st.session_state.workspace_pending_search:
            q = st.session_state.workspace_pending_search
            st.session_state.workspace_pending_search = None
            st.session_state.workspace_messages.append({"role": "user", "content": q})
            results = run_search(q, None, None, None, 10, ws_mode, session_id=sid)
            st.session_state.workspace_messages.append(
                {"role": "assistant", "content": results.get("answer", ""), "results": results}
            )
            st.rerun()

        if prompt := st.chat_input("Ask about your uploaded data…", key="ws_chat_input"):
            st.session_state.workspace_messages.append({"role": "user", "content": prompt})
            results = run_search(prompt, None, None, None, 10, ws_mode, session_id=sid)
            st.session_state.workspace_messages.append(
                {"role": "assistant", "content": results.get("answer", ""), "results": results}
            )
            st.rerun()

    with tab_manage:
        st.session_state.workspace_scope_chat = st.toggle(
            "Use this workspace in the main Assistant",
            value=st.session_state.get("workspace_scope_chat", True),
            help="When on, the Assistant page searches only your workspace data.",
        )
        if st.button("Open Assistant scoped to this workspace", key="ws_go_assistant"):
            st.session_state.workspace_scope_chat = True
            st.session_state.nav_page = "Assistant"
            st.rerun()
        st.divider()
        st.warning("Ending the workspace permanently deletes all nodes and files you created.")
        if st.button("End workspace & delete data", type="primary", key="ws_end"):
            api_workspace_end(sid)
            st.session_state.workspace_session_id = None
            st.session_state.workspace_expires_at = None
            st.session_state.workspace_scope_chat = False
            st.session_state.workspace_messages = []
            st.success("Workspace ended and data deleted.")
            st.rerun()


def render_map_page():
    st.subheader("Well map")
    st.caption("Spatial view of wells with UTM coordinates (3,000+ mapped).")

    map_filter = st.text_input("Filter well code prefix", placeholder="e.g. PZ (leave empty for all)", key="map_filter")
    prefix = map_filter.strip().upper()
    wells = fetch_wells_map(q=prefix, limit=5000)
    if not wells:
        if prefix:
            st.warning(f"No mapped wells match prefix **{prefix}**. Try a shorter code (e.g. `P` instead of `PZ-062`).")
        else:
            st.error(
                "No wells with coordinates found. Check Neo4j has Well nodes with xutm/yutm, "
                "or restart the API (`stop.bat` then `start.bat`) if endpoints were recently added."
            )
        return

    st.caption(f"Showing {len(wells):,} wells with UTM coordinates" + (f" matching **{prefix}**" if prefix else ""))

    df = pd.DataFrame(wells)
    selected = st.selectbox(
        "Highlight well",
        options=["— None —"] + df["wellcode"].tolist(),
        key="map_well_select",
    )

    fig = px.scatter(
        df,
        x="xutm",
        y="yutm",
        hover_name="wellcode",
        hover_data=["location", "area", "rig"],
        title="Well locations (UTM)",
    )
    if selected and selected != "— None —":
        row = df[df["wellcode"] == selected].iloc[0]
        fig.add_trace(
            go.Scatter(
                x=[row["xutm"]],
                y=[row["yutm"]],
                mode="markers+text",
                marker=dict(size=14, color="red"),
                text=[selected],
                textposition="top center",
                name=selected,
            )
        )
    fig.update_layout(height=520, xaxis_title="Easting (UTM)", yaxis_title="Northing (UTM)")
    st.plotly_chart(fig, width="stretch", key="well_map_chart")

    if selected and selected != "— None —":
        if st.button(f"Open {selected} in Well explorer", key="map_to_explorer", width="stretch"):
            st.session_state.selected_well = selected
            st.session_state.nav_page = "Well explorer"
            st.rerun()


def render_assistant_page(wellcode_filter, date_from, date_to, result_limit, answer_mode):
    ws_id = _active_workspace_id()
    follow_up = st.session_state.pop("engineering_follow_up", None)
    if follow_up and follow_up["session_id"] == ws_id:
        submit_question(**follow_up, answer_mode="drilling_engineer")
    if ws_id:
        st.info(
            f"Searching **your workspace** `{ws_id[:12]}…` only. "
            "Turn off **Search my workspace only** in the sidebar to query the full private graph."
        )
    elif st.session_state.get("workspace_session_id") and not st.session_state.get("workspace_scope_chat"):
        st.caption(
            f"Workspace `{st.session_state.workspace_session_id[:12]}…` is active but not scoped — "
            "enable **Search my workspace only** in the sidebar or use **Build graph → Chat**."
        )

    last_assistant_idx = next(
        (i for i in range(len(st.session_state.messages) - 1, -1, -1)
         if st.session_state.messages[i]["role"] == "assistant"),
        -1,
    )

    for idx, message in enumerate(st.session_state.messages):
        with st.chat_message(message["role"]):
            if message["role"] == "assistant" and message.get("results"):
                render_assistant_results(
                    message["results"],
                    key_prefix=f"msg_{idx}",
                    compact=(idx != last_assistant_idx),
                )
                follow_up = message.get("follow_up")
                if idx == last_assistant_idx and follow_up and follow_up["session_id"] == ws_id:
                    st.button(
                        follow_up["question"], key=f"engineering_details_{idx}",
                        on_click=st.session_state.update, args=({"engineering_follow_up": follow_up},),
                    )
            elif message["role"] == "user":
                language = report_language(message["content"])
                with st.container(key=f"drilling_report_{language}_question_{idx}"):
                    st.markdown(message["content"])
            else:
                st.markdown(message["content"])

    if st.session_state.pending_search:
        q = st.session_state.pending_search
        st.session_state.pending_search = None
        submit_question(q, wellcode_filter, date_from, date_to, result_limit, answer_mode, session_id=ws_id)
        st.rerun()

    if prompt := st.chat_input("Ask about wells, problems, mud, bits, dates…"):
        submit_question(prompt, wellcode_filter, date_from, date_to, result_limit, answer_mode, session_id=ws_id)
        st.rerun()

    if not st.session_state.messages:
        hint = (
            "Ask a question about **your workspace** data below."
            if ws_id
            else "Ask a question below or pick an **example** in the sidebar. "
            "Use **Quick search** by default; try **Hybrid** or **Deep analysis** under Advanced."
        )
        st.info(hint)


# --- App ---
init_session_state()

head_l, head_r = st.columns([5, 1])
with head_l:
    st.markdown('<p class="dra-title">Drilling Report Assistant</p>', unsafe_allow_html=True)
    st.markdown(
        '<p class="dra-subtitle">Ask questions across 600,000+ daily drilling reports.</p>',
        unsafe_allow_html=True,
    )
with head_r:
    if check_api_health():
        st.success("Connected")
    else:
        st.error("Offline")
        st.caption("Run `start.bat` or `uvicorn graph_rag.api:app --port 8002`")
        st.stop()

with st.sidebar:
    st.header("Navigate")
    page = st.radio(
        "Page",
        ["Assistant", "Build graph", "Submit data", "Graph editor", "Well explorer", "Map view"],
        key="nav_page",
        label_visibility="collapsed",
    )

    if st.session_state.get("workspace_session_id"):
        st.divider()
        st.markdown("**Graph workspace**")
        st.caption(f"`{st.session_state.workspace_session_id[:12]}…`")
        st.session_state.workspace_scope_chat = st.toggle(
            "Search my workspace only",
            value=st.session_state.get("workspace_scope_chat", False),
            help="Limit Assistant queries to CSV data you uploaded in Build graph.",
        )

    st.divider()
    st.header("Filters")
    ws_scope = _active_workspace_id() or ""
    wellcode_filter = render_well_picker(session_scope=ws_scope or "")
    if wellcode_filter:
        st.session_state.selected_well = wellcode_filter
    elif st.session_state.selected_well:
        wellcode_filter = st.session_state.selected_well
    c1, c2 = st.columns(2)
    with c1:
        date_from = st.date_input("From", value=None)
    with c2:
        date_to = st.date_input("To", value=None)
    result_limit = st.slider("Max results shown", 5, 50, 10)

    if not ws_scope:
        render_drilling3_sync()

    if page == "Assistant":
        st.divider()
        st.header("Search mode")
        st.caption("Quick search is the default for everyday questions.")
        answer_mode = "simple"
        with st.expander("Advanced search modes", expanded=False):
            search_modes = {
                "simple": "Quick search",
                "hybrid": "Hybrid search",
                "llm": "Deep analysis",
                "drilling_engineer": "Drilling Engineer / مهندس حفاری",
            }
            answer_mode = st.radio(
                "Search mode", search_modes.keys(), format_func=search_modes.__getitem__,
                key="advanced_search_mode", label_visibility="collapsed",
            )
            if answer_mode == "drilling_engineer":
                st.caption("چاه را انتخاب کنید و بپرسید «خلاصه عملیات حفاری را بده».")

        st.divider()
        st.header("Examples")
        for i, example in enumerate(EXAMPLE_QUERIES):
            label = example if len(example) <= 38 else example[:38] + "…"
            if st.button(label, key=f"ex_{i}", width="stretch"):
                st.session_state.pending_search = example
                st.rerun()

        if st.session_state.messages:
            st.divider()
            if st.button("Clear conversation", width="stretch"):
                st.session_state.messages = []
                st.session_state.pending_search = None
                st.rerun()
    else:
        answer_mode = "simple"

if page == "Assistant":
    render_assistant_page(wellcode_filter, date_from, date_to, result_limit, answer_mode)
elif page == "Build graph":
    render_graph_workspace_page()
elif page == "Submit data":
    render_submit_page()
elif page == "Graph editor":
    render_object_editor_page()
elif page == "Well explorer":
    render_well_explorer_page(wellcode_filter)
else:
    render_map_page()

st.caption("On-premises · Neo4j knowledge graph")
