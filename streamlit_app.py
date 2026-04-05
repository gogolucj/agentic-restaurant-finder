"""한국 맛집 파인더 - Streamlit 웹 앱.

FastAPI 서버(`server.py`)의 `/query/stream` 엔드포인트를 SSE로 호출해
실시간 스트리밍으로 한국 음식점 추천 결과를 표시한다.

## 실행 방법

```bash
# FastAPI 서버 먼저 실행
uvicorn server:app --port 8000

# Streamlit 앱 실행
streamlit run streamlit_app.py
```

## 환경변수

- `API_URL`: FastAPI 서버 주소 (기본값: `http://localhost:8000`)
"""

import json
import logging
import os
import re
import time
import traceback
import urllib.error
import urllib.request
import uuid
from typing import Generator

import requests
import streamlit as st

logger = logging.getLogger(__name__)

# ── 설정 ────────────────────────────────────────────────────────────────────

API_URL = os.getenv("API_URL", "http://localhost:8000")

# 에이전트 파이프라인 노드 레이블 (순서 유지)
NODE_LABELS: dict[str, tuple[str, str]] = {
    "coordinator":  ("🧭", "전략 수립"),
    "planner":      ("📋", "세부 계획"),
    "search_agent": ("🔍", "맛집 검색"),
    "supervisor":   ("✍️",  "답변 작성"),
    "evaluator":    ("⚖️",  "품질 검토"),
    "final_output": ("✨", "최종 정리"),
}

# 한국 음식 카테고리별 예시 쿼리
EXAMPLE_QUERIES: list[dict] = [
    {"emoji": "🥩", "category": "고기",   "query": "홍대 근처 삼겹살 맛집 추천해줘"},
    {"emoji": "🍜", "category": "국물",   "query": "강남역 해장국 맛집 알려줘"},
    {"emoji": "🍣", "category": "일식",   "query": "신사동 점심 스시 추천해줘"},
    {"emoji": "🍕", "category": "양식",   "query": "합정 분위기 좋은 파스타 맛집"},
    {"emoji": "🐟", "category": "해산물", "query": "노량진 회 맛집 예산 2만원으로 알려줘"},
    {"emoji": "🍗", "category": "치킨",   "query": "이태원 치킨 맛집 리뷰 좋은 곳"},
    {"emoji": "🥘", "category": "찌개",   "query": "종로 부대찌개 3인 예산 알려줘"},
    {"emoji": "🍚", "category": "한정식", "query": "인사동 한정식 분위기 좋은 곳"},
]

# ── 페이지 설정 ──────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="한국 맛집 파인더",
    page_icon="🍽️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── 전역 CSS ─────────────────────────────────────────────────────────────────

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Noto+Serif+KR:wght@300;400;600&family=Inter:wght@300;400;500&family=Noto+Sans+KR:wght@300;400;500&display=swap');

/* ── 기본 ── */
html, body, [class*="css"] { font-family: 'Inter', 'Noto Sans KR', sans-serif; }
.stApp { background: #080808; color: #ddd8ce; }
.block-container { padding: 0 2.5rem 6rem; max-width: 860px; margin: 0 auto; }

/* ── 사이드바 ── */
section[data-testid="stSidebar"] {
    background: #0d0d0d;
    border-right: 1px solid #1a1a1a;
}
section[data-testid="stSidebar"] * { color: #857d6e !important; }

/* ── 입력 영역 ── */
.stTextArea textarea {
    background: #0f0f0f !important;
    border: 1px solid #222 !important;
    border-radius: 8px !important;
    color: #ddd8ce !important;
    font-family: 'Noto Sans KR', sans-serif !important;
    font-size: 0.93rem !important;
    padding: 1rem 1.3rem !important;
    caret-color: #c8a050;
    transition: border-color 0.25s, box-shadow 0.25s;
    resize: none !important;
    line-height: 1.7 !important;
}
.stTextArea textarea:focus {
    border-color: #c8a05060 !important;
    box-shadow: 0 0 0 3px #c8a05010 !important;
}
.stTextArea textarea::placeholder { color: #2a2820 !important; }

/* ── 버튼 ── */
.stButton > button {
    background: linear-gradient(135deg, #1a1710 0%, #141208 100%) !important;
    border: 1px solid #c8a05050 !important;
    border-radius: 6px !important;
    color: #c8a050 !important;
    font-family: 'Noto Sans KR', sans-serif !important;
    font-size: 0.8rem !important;
    letter-spacing: 0.1em !important;
    padding: 0.65rem 1.5rem !important;
    transition: all 0.2s !important;
    width: 100% !important;
}
.stButton > button:hover {
    background: linear-gradient(135deg, #c8a050 0%, #e0bc60 100%) !important;
    border-color: #c8a050 !important;
    color: #080808 !important;
    box-shadow: 0 4px 20px #c8a05030 !important;
}
.stButton > button:disabled { opacity: 0.25 !important; }

/* ── 파이프라인 ── */
.pipeline-wrap {
    display: flex;
    gap: 0.25rem;
    justify-content: center;
    flex-wrap: wrap;
    padding: 0.9rem 1.2rem;
    background: #0c0c0c;
    border: 1px solid #1a1a1a;
    border-radius: 10px;
    margin: 1rem 0;
}
.step-chip {
    display: inline-flex;
    align-items: center;
    gap: 0.3rem;
    padding: 0.3rem 0.8rem;
    border-radius: 20px;
    font-size: 0.68rem;
    letter-spacing: 0.04em;
    border: 1px solid transparent;
    transition: all 0.3s ease;
    font-weight: 400;
}
.step-pending { background: #111; color: #2e2c28; border-color: #1c1c1c; }
.step-active  {
    background: linear-gradient(135deg, #c8a05018, #c8a05008);
    color: #c8a050;
    border-color: #c8a05045;
    box-shadow: 0 0 12px #c8a05020;
    animation: pulse 1.8s ease-in-out infinite;
}
.step-done    { background: #0d150e; color: #5a9a6a; border-color: #1e3020; }

@keyframes pulse {
    0%, 100% { opacity: 1; box-shadow: 0 0 12px #c8a05020; }
    50%       { opacity: 0.7; box-shadow: 0 0 20px #c8a05035; }
}

/* ── 채팅 ── */
.chat-wrap {
    width: 100%;
    display: flex;
    flex-direction: column;
    gap: 1.8rem;
}

/* 사용자 행: 버블 + 아바타를 가로로 배치, 오른쪽 정렬 */
.msg-row-user {
    align-self: stretch;
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 0.75rem;
    width: 100%;
}
.msg-user {
    flex: 1;
    background: linear-gradient(135deg, #141210 0%, #100e0c 100%);
    border: 1px solid #2a2218;
    border-radius: 12px 12px 2px 12px;
    padding: 0.9rem 1.3rem;
    font-size: 0.9rem;
    color: #c8c0a8;
    line-height: 1.7;
}

/* "나" 원형 아바타 배지 */
.msg-avatar-user {
    width: 36px;
    height: 36px;
    min-width: 36px;
    border-radius: 50%;
    background: linear-gradient(135deg, #2a2016 0%, #1a140c 100%);
    border: 1px solid #c8a05055;
    box-shadow: 0 0 12px #c8a05028, 0 2px 10px rgba(0,0,0,0.55);
    display: flex;
    align-items: center;
    justify-content: center;
    font-family: 'Noto Sans KR', sans-serif;
    font-size: 0.88rem;
    font-weight: 600;
    color: #c8a050;
    flex-shrink: 0;
}

.msg-ai {
    width: 100%;
    background: #0e0e0e;
    border: 1px solid #1e1e1e;
    border-radius: 2px 12px 12px 12px;
    padding: 1.2rem 1.6rem;
    font-size: 0.88rem;
    color: #d0c8b8;
    line-height: 1.85;
    position: relative;
}
.msg-ai::before {
    content: '';
    position: absolute;
    left: 0; top: 0; bottom: 0;
    width: 2px;
    background: linear-gradient(180deg, #c8a050 0%, #c8a05030 100%);
    border-radius: 2px 0 0 2px;
}
.msg-label {
    font-size: 0.58rem;
    letter-spacing: 0.22em;
    text-transform: uppercase;
    margin-bottom: 0.45rem;
    font-weight: 500;
}
.msg-label-ai { color: #c8a050b0; font-size: 1rem; letter-spacing: 0.1em; margin-top: 1.5rem; }

/* AI 메시지 내 마크다운 */
.msg-ai h2     { font-family: 'Noto Serif KR', serif; font-size: 1.05rem;
                 color: #c8a050; font-weight: 400; margin: 1.2em 0 0.6em; border-bottom: 1px solid #2a2418; padding-bottom: 0.3em; }
.msg-ai h3     { font-family: 'Noto Serif KR', serif; font-size: 0.97rem;
                 color: #c8a050; font-weight: 400; margin: 1em 0 0.4em; }
.msg-ai strong { color: #d4b060; font-weight: 500; }
.msg-ai code   { background: #161410; border: 1px solid #2a2420; border-radius: 3px;
                 padding: 0.1em 0.4em; font-size: 0.82em; color: #c8b080; }
.msg-ai hr     { border: none; border-top: 1px solid #1e1e1e; margin: 0.9em 0; }
.msg-ai ul     { margin: 0.3em 0 0.7em 1.4em; padding: 0; }
.msg-ai li     { margin-bottom: 0.35em; }

/* ── 사고 과정 로그 ── */
.thinking-wrap {
    width: 100%;
    margin-bottom: 0.8rem;
    display: flex;
    flex-direction: column;
    gap: 0.3rem;
}
.thinking-entry {
    background: #0c0c0c;
    border: 1px solid #181818;
    border-left: 2px solid #282420;
    border-radius: 6px;
    padding: 0.65rem 1rem;
    transition: border-left-color 0.3s;
}
.thinking-node {
    font-size: 0.6rem;
    letter-spacing: 0.18em;
    text-transform: uppercase;
    color: #c8a05055;
    margin-bottom: 0.35rem;
    font-weight: 500;
}
.thinking-content {
    font-size: 0.76rem;
    color: #4a4538;
    line-height: 1.65;
    white-space: pre-wrap;
    word-break: break-word;
}

/* ── 빈 화면 ── */
.empty-state {
    text-align: center;
    padding: 5rem 2rem 2rem;
}
.empty-icon  { font-size: 2.5rem; display: block; margin-bottom: 1.2rem; opacity: 0.4; }
.empty-title { font-family: 'Noto Serif KR', serif; font-size: 1.4rem;
               font-weight: 300; color: #2e2c28; letter-spacing: 0.06em; }
.empty-desc  { font-size: 0.78rem; color: #252320; margin-top: 0.6rem; line-height: 1.7; }

/* ── 예시 쿼리 그리드 ── */
.example-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 0.5rem;
    max-width: 600px;
    margin: 2rem auto 0;
}

/* ── 스트리밍 커서 ── */
.cursor::after {
    content: '▋';
    color: #c8a050;
    animation: blink 0.9s step-end infinite;
}
@keyframes blink { 0%, 100% { opacity: 1; } 50% { opacity: 0; } }

/* ── 세션 배지 ── */
.session-badge {
    font-size: 0.58rem;
    letter-spacing: 0.18em;
    color: #252320;
    text-align: center;
    padding: 0.5rem;
    border-top: 1px solid #161616;
    margin-top: 1rem;
}

/* ── 구분선·스크롤바 ── */
hr { border-color: #161616 !important; }
::-webkit-scrollbar       { width: 3px; }
::-webkit-scrollbar-track { background: transparent; }
::-webkit-scrollbar-thumb { background: #222; border-radius: 3px; }

/* ── 사고 과정 expander ── */
.streamlit-expanderHeader {
    background: #0c0c0c !important;
    border: 1px solid #1e1e1e !important;
    border-radius: 6px !important;
    color: #c8a05070 !important;
    font-size: 0.68rem !important;
    letter-spacing: 0.14em !important;
    padding: 0.45rem 0.9rem !important;
    margin-top: 0.4rem !important;
}
.streamlit-expanderHeader:hover {
    border-color: #c8a05040 !important;
    color: #c8a050a0 !important;
}
.streamlit-expanderContent {
    background: #080808 !important;
    border: 1px solid #181818 !important;
    border-top: none !important;
    border-radius: 0 0 6px 6px !important;
    padding: 0.6rem 0 !important;
}

/* ── Streamlit 기본 요소 숨김 ── */
#MainMenu, footer, header { visibility: hidden; }
</style>
""", unsafe_allow_html=True)


# ── 세션 상태 초기화 ─────────────────────────────────────────────────────────


def _init_session_state() -> None:
    """Streamlit 세션 상태 초기값을 설정한다."""
    defaults = {
        "messages":        [],          # {"role": "user"|"assistant", "content": str}
        "session_id":      str(uuid.uuid4()),
        "is_streaming":    False,
        "active_node":     "",
        "completed_nodes": [],
        "thinking_log":    [],          # {"node": str, "label": str, "content": str}
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


_init_session_state()


# ── SSE 스트리밍 ──────────────────────────────────────────────────────────────


def stream_answer(user_query: str, session_id: str) -> Generator[dict, None, None]:
    """FastAPI /query/stream 엔드포인트를 SSE로 호출하고 이벤트를 yield한다.

    urllib을 사용해 인코딩 문제 없이 한국어 쿼리를 전송한다.

    Args:
        user_query: 사용자 질문.
        session_id: 현재 세션 ID.

    Yields:
        파싱된 SSE 이벤트 딕셔너리.
    """
    try:
        body = json.dumps(
            {"user_query": user_query, "session_id": session_id},
            ensure_ascii=False,
        ).encode("utf-8")

        req = urllib.request.Request(
            f"{API_URL}/query/stream",
            data=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )

        # SSE 스트림을 한 줄씩 읽어 JSON 이벤트로 파싱
        with urllib.request.urlopen(req, timeout=180) as resp:
            for raw_line in resp:
                line = raw_line.rstrip(b"\r\n")
                if line.startswith(b"data: "):
                    try:
                        yield json.loads(line[6:].decode("utf-8"))
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        pass

    except urllib.error.URLError:
        yield {
            "type": "error",
            "error": f"서버에 연결할 수 없습니다. ({API_URL})\nFastAPI 서버가 실행 중인지 확인하세요.",
        }
    except Exception as e:
        logger.error("stream_answer 오류: %s", traceback.format_exc())
        yield {"type": "error", "error": str(e)}


# ── 렌더링 헬퍼 ──────────────────────────────────────────────────────────────


def _md_to_html(text: str) -> str:
    """마크다운 텍스트를 HTML로 변환한다 (주요 문법만 지원)."""
    lines = text.split("\n")
    html_lines: list[str] = []
    in_ul = False

    for line in lines:
        if line.startswith("### "):
            if in_ul: html_lines.append("</ul>"); in_ul = False
            html_lines.append(f"<h3>{line[4:].strip()}</h3>")
        elif line.startswith("## "):
            if in_ul: html_lines.append("</ul>"); in_ul = False
            html_lines.append(f"<h2>{line[3:].strip()}</h2>")
        elif line.startswith("# "):
            if in_ul: html_lines.append("</ul>"); in_ul = False
            html_lines.append(f"<h2>{line[2:].strip()}</h2>")
        elif re.match(r"^-{3,}\s*$", line):
            if in_ul: html_lines.append("</ul>"); in_ul = False
            html_lines.append("<hr>")
        elif re.match(r"^[-*] ", line):
            if not in_ul: html_lines.append("<ul>"); in_ul = True
            html_lines.append(f"<li>{line[2:].strip()}</li>")
        elif re.match(r"^\d+\. ", line):
            if in_ul: html_lines.append("</ul>"); in_ul = False
            item = re.sub(r"^\d+\.\s*", "", line).strip()
            html_lines.append(f"<li>{item}</li>")
        elif not line.strip():
            if in_ul: html_lines.append("</ul>"); in_ul = False
            html_lines.append("<br>")
        else:
            if in_ul: html_lines.append("</ul>"); in_ul = False
            html_lines.append(line)

    if in_ul:
        html_lines.append("</ul>")

    html = "\n".join(html_lines)
    html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html)
    html = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", html)
    html = html.replace("\n", "")
    return html


def _render_message(role: str, content: str, streaming: bool = False) -> None:
    """채팅 메시지를 역할에 따라 스타일링해 렌더링한다.

    Args:
        role     : `"user"` 또는 `"assistant"`.
        content  : 메시지 내용.
        streaming: 스트리밍 중이면 커서를 표시한다.
    """
    cursor = '<span class="cursor"></span>' if streaming else ""
    if role == "user":
        st.markdown(
            f'<div class="msg-row-user">'
            f'<div class="msg-user">{content}</div>'
            f'<div class="msg-avatar-user">나</div>'
            f'</div>',
            unsafe_allow_html=True,
        )
    else:
        # 앞뒤 코드 펜스(```) 제거 후 마크다운 → HTML 변환
        content = re.sub(r"^```[^\n]*\n?", "", content.strip())
        content = re.sub(r"\n?```\s*$", "", content.strip())
        rendered = _md_to_html(content)
        st.markdown(
            f'<div class="msg-label msg-label-ai">🍽 AI 맛집 가이드</div>'
            f'<div class="msg-ai">{rendered}{cursor}</div>',
            unsafe_allow_html=True,
        )


def _render_pipeline(active: str, done: list) -> None:
    """에이전트 파이프라인 진행 상태를 칩 형태로 렌더링한다.

    Args:
        active: 현재 실행 중인 노드 이름.
        done  : 완료된 노드 이름 목록.
    """
    chips = []
    for node, (icon, label) in NODE_LABELS.items():
        if node in done:
            cls, icon = "step-done", "✓"
        elif node == active:
            cls = "step-active"
        else:
            cls = "step-pending"
        chips.append(f'<span class="step-chip {cls}">{icon} {label}</span>')

    st.markdown(
        f'<div class="pipeline-wrap">{"".join(chips)}</div>',
        unsafe_allow_html=True,
    )


def _render_thinking_log(log: list, active_node: str = "") -> None:
    """각 노드의 중간 출력을 순서대로 렌더링한다."""
    if not log:
        return

    def _entry_html(e: dict) -> str:
        etype = e.get("type", "log")
        label = e.get("label", "")
        content = e.get("content", "")

        if etype == "think":
            icon = "💭"
            border = "#c8a05030"
        elif etype == "tool_call":
            tool = e.get("tool", "")
            args = e.get("args", {})
            icon = "🔧"
            border = "#4a8a6a30"
            content = f"{tool}\n{json.dumps(args, ensure_ascii=False, indent=2)}"
        elif etype == "tool_result":
            icon = "📤"
            border = "#4a6a8a30"
        else:
            icon = ""
            border = "#28241e30"

        node_html = f'{icon} {label}'.strip() if label else icon
        safe_content = content.replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")
        return (
            f'<div class="thinking-entry" style="border-left-color:{border}">'
            f'<div class="thinking-node">{node_html}</div>'
            f'<div class="thinking-content">{safe_content}</div>'
            f'</div>'
        )

    entries = "".join(_entry_html(e) for e in log)
    st.markdown(f'<div class="thinking-wrap">{entries}</div>', unsafe_allow_html=True)


def _check_server() -> bool:
    """FastAPI 서버 연결 상태를 확인한다."""
    try:
        r = requests.get(f"{API_URL}/", timeout=2)
        return r.status_code == 200
    except Exception:
        return False


# ── 사이드바 ─────────────────────────────────────────────────────────────────

with st.sidebar:
    st.markdown("""
    <div style="padding: 1.5rem 0 1rem;">
        <div style="font-family: 'Noto Serif KR', serif; font-size: 1.1rem;
                    background: linear-gradient(135deg, #d4aa55, #f0cc70);
                    -webkit-background-clip: text; -webkit-text-fill-color: transparent;
                    letter-spacing: 0.1em; font-weight: 300;">
            한국 맛집 파인더
        </div>
        <div style="font-size: 0.58rem; letter-spacing: 0.32em; color: #2a2820;
                    text-transform: uppercase; margin-top: 0.4rem; font-weight: 400;">
            AI Multi-Agent Guide
        </div>
    </div>
    <hr style="border-color: #181818; margin: 0 0 1.4rem;">
    """, unsafe_allow_html=True)

    # 새 대화 버튼
    if st.button("＋  새 대화"):
        st.session_state.messages = []
        st.session_state.session_id = str(uuid.uuid4())
        st.session_state.is_streaming = False
        st.session_state.active_node = ""
        st.session_state.completed_nodes = []
        st.session_state.thinking_log = []
        st.rerun()

    # 상태 강제 리셋 (스트리밍이 고착됐을 때)
    if st.session_state.is_streaming:
        if st.button("⚠️ 응답 중단 / 리셋"):
            st.session_state.is_streaming = False
            st.session_state.active_node = ""
            st.session_state.completed_nodes = []
            st.rerun()

    st.markdown("<br>", unsafe_allow_html=True)

    # 서버 연결 상태
    st.markdown(
        '<div style="font-size:0.58rem; letter-spacing:0.18em; text-transform:uppercase; '
        'color:#252320; margin-bottom:0.6rem; font-weight:500;">SERVER</div>',
        unsafe_allow_html=True,
    )
    if _check_server():
        st.markdown(
            '<div style="font-size:0.75rem; color:#5a9a6a; display:flex; align-items:center; gap:0.4rem;">'
            '<span style="width:6px;height:6px;border-radius:50%;background:#5a9a6a;display:inline-block;'
            'box-shadow:0 0 6px #5a9a6a80;"></span> 연결됨</div>',
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            '<div style="font-size:0.75rem; color:#9a5a5a; display:flex; align-items:center; gap:0.4rem;">'
            '<span style="width:6px;height:6px;border-radius:50%;background:#9a5a5a;display:inline-block;"></span>'
            ' 연결 안 됨</div>',
            unsafe_allow_html=True,
        )

    st.markdown("<br>", unsafe_allow_html=True)

    # 카테고리
    st.markdown("""
    <div style="font-size:0.58rem; letter-spacing:0.18em; text-transform:uppercase;
                color:#252320; margin-bottom:0.8rem; font-weight:500;">CATEGORY</div>
    <div style="font-size:0.76rem; color:#383530; line-height:2.1;">
        🥩 고기 &nbsp;·&nbsp; 🍜 국물 &nbsp;·&nbsp; 🍣 일식<br>
        🍕 양식 &nbsp;·&nbsp; 🐟 해산물 &nbsp;·&nbsp; 🍗 치킨<br>
        🥘 찌개 &nbsp;·&nbsp; 🍚 한정식 &nbsp;·&nbsp; 🍰 카페
    </div>
    """, unsafe_allow_html=True)

    st.markdown("<br>", unsafe_allow_html=True)

    # 사용 팁
    st.markdown("""
    <div style="font-size:0.58rem; letter-spacing:0.18em; text-transform:uppercase;
                color:#252320; margin-bottom:0.8rem; font-weight:500;">TIP</div>
    <div style="font-size:0.75rem; color:#383530; line-height:2;">
        지역 + 음식 종류로 검색<br>
        예산·인원수 함께 입력<br>
        이전 추천 이어서 질문 가능
    </div>
    """, unsafe_allow_html=True)

    # 세션 ID
    st.markdown(
        f'<div class="session-badge">{st.session_state.session_id[:8].upper()}</div>',
        unsafe_allow_html=True,
    )


# ── 메인 영역 ─────────────────────────────────────────────────────────────────

# ── 채팅 히스토리 ────────────────────────────────────────────────────────────

chat_placeholder = st.empty()
with chat_placeholder.container():
    if not st.session_state.messages:
        # 빈 화면 안내
        st.markdown("""
        <div class="empty-state">
            <span class="empty-icon">🍽</span>
            <div class="empty-title">오늘 어디서 드실 건가요?</div>
            <div class="empty-desc">
                지역과 음식 종류, 예산을 알려주세요<br>
                AI가 맞춤 맛집을 찾아드립니다
            </div>
        </div>
        """, unsafe_allow_html=True)

        # 예시 쿼리 버튼 (2열 그리드)
        def _pick_example(q: str) -> None:
            st.session_state["_submit_query"] = q

        st.markdown('<div class="example-grid">', unsafe_allow_html=True)
        cols = st.columns(2)
        for i, ex in enumerate(EXAMPLE_QUERIES):
            with cols[i % 2]:
                label = f"{ex['emoji']} {ex['query']}"
                st.button(
                    label,
                    key=f"ex_{i}",
                    on_click=_pick_example,
                    args=(ex["query"],),
                )
        st.markdown("</div>", unsafe_allow_html=True)
    else:
        # 기존 메시지 출력
        st.markdown('<div class="chat-wrap">', unsafe_allow_html=True)
        for i, msg in enumerate(st.session_state.messages):
            _render_message(msg["role"], msg["content"])
            # 어시스턴트 메시지에 thinking_log가 있으면 토글 expander 표시
            if msg["role"] == "assistant" and msg.get("thinking_log"):
                with st.expander(f"🔍 사고 과정 ({len(msg['thinking_log'])}개 항목)", expanded=False):
                    _render_thinking_log(msg["thinking_log"])
        st.markdown("</div>", unsafe_allow_html=True)

# 파이프라인 진행 표시 (스트리밍 중에만)
pipeline_placeholder = st.empty()
thinking_placeholder = st.empty()
if st.session_state.is_streaming:
    with pipeline_placeholder:
        _render_pipeline(
            st.session_state.active_node,
            st.session_state.completed_nodes,
        )
    with thinking_placeholder:
        _render_thinking_log(st.session_state.thinking_log)

# ── 입력창 ───────────────────────────────────────────────────────────────────

st.markdown("<br>", unsafe_allow_html=True)
input_col, btn_col = st.columns([5, 1])

with input_col:
    user_input = st.text_area(
        label="질문 입력",
        label_visibility="collapsed",
        placeholder="예) 홍대 삼겹살 맛집 3인 예산으로 추천해줘",
        height=80,
        key="chat_input",
        disabled=st.session_state.is_streaming,
    )

with btn_col:
    st.markdown("<br>", unsafe_allow_html=True)
    send_clicked = st.button(
        "검색",
        disabled=st.session_state.is_streaming or not (user_input or "").strip(),
        key="send_btn",
    )

# 예시 자동 제출 처리
if "_submit_query" in st.session_state:
    auto_query = st.session_state["_submit_query"]
    del st.session_state["_submit_query"]
else:
    auto_query = None
query_to_run = auto_query or ((user_input or "").strip() if send_clicked else None)


# ── 스트리밍 실행 ─────────────────────────────────────────────────────────────

if query_to_run and not st.session_state.is_streaming:
    st.session_state.is_streaming = True
    st.session_state.active_node = ""
    st.session_state.completed_nodes = []
    st.session_state.thinking_log = []

    st.session_state.messages.append({"role": "user", "content": query_to_run})

    answer_chunks: list[str] = []
    session_id = st.session_state.session_id

    with chat_placeholder.container():
        st.markdown('<div class="chat-wrap">', unsafe_allow_html=True)
        for msg in st.session_state.messages:
            _render_message(msg["role"], msg["content"])
            if msg["role"] == "assistant" and msg.get("thinking_log"):
                with st.expander(f"🔍 사고 과정 ({len(msg['thinking_log'])}개 항목)", expanded=False):
                    _render_thinking_log(msg["thinking_log"])
        answer_placeholder = st.empty()
        st.markdown("</div>", unsafe_allow_html=True)

    try:
        # SSE 이벤트 처리
        for event in stream_answer(query_to_run, session_id):
            etype = event.get("type")

            if etype == "node_start":
                node = event.get("node", "")
                st.session_state.active_node = node
                with pipeline_placeholder:
                    _render_pipeline(node, st.session_state.completed_nodes)

            elif etype == "node_complete":
                node = event.get("node", "")
                if node not in st.session_state.completed_nodes:
                    st.session_state.completed_nodes.append(node)
                st.session_state.active_node = ""

            elif etype == "node_update":
                data = event.get("data", {})
                node = event.get("node", "")
                label = NODE_LABELS.get(node, ("⚙️", node))[1]

                content = (
                    data.get("core_plan")
                    or data.get("subtask")
                    or data.get("tool_trace")
                    or data.get("draft_answer")
                    or data.get("eval_feedback")
                )
                if content:
                    st.session_state.thinking_log.append({
                        "label": label,
                        "type": "log",
                        "content": content[:600],
                    })

                for trace_entry in data.get("thinking_trace", []):
                    etype_t = trace_entry.get("type", "")
                    if etype_t == "think":
                        st.session_state.thinking_log.append({
                            "label": label,
                            "type": "think",
                            "content": trace_entry.get("content", "")[:800],
                        })
                    elif etype_t == "tool_call":
                        st.session_state.thinking_log.append({
                            "label": label,
                            "type": "tool_call",
                            "tool": trace_entry.get("tool", ""),
                            "args": trace_entry.get("args", {}),
                            "content": "",
                        })
                    elif etype_t == "tool_result":
                        st.session_state.thinking_log.append({
                            "label": label,
                            "type": "tool_result",
                            "tool": trace_entry.get("tool", ""),
                            "content": trace_entry.get("content", "")[:600],
                        })

                if st.session_state.thinking_log:
                    with thinking_placeholder:
                        _render_thinking_log(st.session_state.thinking_log)

                chunk = data.get("final_answer")
                if chunk:
                    answer_chunks = [chunk]
                    with answer_placeholder:
                        _render_message("assistant", answer_chunks[-1], streaming=True)

            elif etype == "error":
                error_msg = f"⚠️ 오류: {event.get('error', '알 수 없는 오류')}"
                answer_chunks = [error_msg]
                with answer_placeholder:
                    _render_message("assistant", error_msg)

            elif etype == "done":
                break

            time.sleep(0.02)

    except Exception as e:
        logger.error("스트리밍 처리 오류: %s", traceback.format_exc())
        error_msg = f"⚠️ 스트리밍 중 오류: {e}"
        answer_chunks = [error_msg]
        with answer_placeholder:
            _render_message("assistant", error_msg)

    finally:
        # 예외 발생 여부와 관계없이 항상 상태 정리
        final_answer = answer_chunks[-1] if answer_chunks else "답변을 받지 못했습니다."
        st.session_state.messages.append({
            "role": "assistant",
            "content": final_answer,
            "thinking_log": list(st.session_state.thinking_log),
        })

        with pipeline_placeholder:
            _render_pipeline("", list(NODE_LABELS.keys()))
        time.sleep(0.6)
        pipeline_placeholder.empty()
        thinking_placeholder.empty()

        st.session_state.is_streaming = False
        st.session_state.active_node = ""
        st.rerun()
