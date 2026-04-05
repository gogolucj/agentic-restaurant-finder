"""세션 단위 단기 메모리 관리 모듈.

한 턴이 끝날 때마다 tool_trace와 final_answer에서 핵심 정보를 추출해
session_memory에 저장한다.

저장 항목:
    last_user_query   : 직전 사용자 질문
    last_final_answer : 직전 최종 답변 (최대 2000자)
    last_reco         : 직전 추천 식당 목록
    recent_turns      : 최근 5개 턴 기록

활용 목적:
    다음 턴의 coordinator·planner·search_agent가 이전 대화 맥락을 참고해
    "거기서", "첫 번째 식당" 같은 지시어를 올바르게 해석한다.
"""

import logging
import re

from .state import AgentState

logger = logging.getLogger(__name__)

_MAX_ANSWER_LEN   = 2000  # 저장할 최대 답변 길이 (자)
_MAX_RECENT_TURNS = 5     # 보관할 최근 턴 수


def _extract_last_reco(final_answer: str, tool_trace: str) -> list[dict]:
    """final_answer에서 추천 식당 목록을 추출한다.

    final_answer에서 찾지 못하면 tool_trace의 검색 결과를 대신 사용한다.

    Args:
        final_answer: 최종 답변 문자열.
        tool_trace  : 서브 에이전트 도구 실행 결과.

    Returns:
        [{"index": int, "name": str}, ...] 형태의 추천 목록.
    """
    reco: list[dict] = []

    # final_answer에서 다양한 마크다운 패턴으로 식당명 추출 시도
    for pattern in [
        r"###\s*[1-5][️⃣.]?\s*\*\*([^*]+)\*\*",       # ### 1. **식당명**
        r"\[(\d+)\]\s+\*\*([^*]+)\*\*",                # [1] **식당명**
        r"\[(\d+)\]\s+([^\n(]+?)(?:\s*\([^)]+\))?",    # [1] 식당명 (지역)
    ]:
        for match in re.findall(pattern, final_answer, re.MULTILINE):
            # 단일 그룹은 그대로, 두 그룹이면 두 번째가 식당명
            name = (match[1] if isinstance(match, tuple) and len(match) == 2 else match).strip()
            name = re.sub(r"\s*\([^)]+\)\s*$", "", name).strip()
            if name and len(name) > 1 and name not in [r["name"] for r in reco]:
                reco.append({"index": len(reco) + 1, "name": name})
        if reco:
            return reco

    # fallback: tool_trace의 Search Agent 결과에서 추출
    for content in re.findall(r"\[Search Agent 결과\](.*?)(?=\n\n\[|$)", tool_trace, re.DOTALL)[-1:]:
        for idx, name in re.findall(r"\[(\d+)\]\s+([^\n(]+?)(?:\s*\([^)]+\))?", content)[:5]:
            name = re.sub(r"\s*\([^)]+\)\s*$", "", name).strip()
            if name and name not in [r["name"] for r in reco]:
                reco.append({"index": int(idx), "name": name})

    return reco


def update_session_memory(state: AgentState) -> None:
    """한 턴 종료 후 session_memory를 갱신한다.

    tool_trace와 final_answer에서 핵심 정보를 파싱해
    state["session_memory"]에 인플레이스로 저장한다.
    """
    session      = state.get("session_memory") or {}
    user_query   = state.get("user_query", "")
    final_answer = state.get("final_answer", "")
    tool_trace   = state.get("tool_trace", "")

    # 직전 턴 정보 저장
    session["last_user_query"]   = user_query
    session["last_final_answer"] = (
        final_answer[:_MAX_ANSWER_LEN] + "..."
        if len(final_answer) > _MAX_ANSWER_LEN
        else final_answer
    )
    session["last_reco"] = _extract_last_reco(final_answer, tool_trace)

    # 최근 N개 턴 기록 유지 (오래된 것은 자동 제거)
    recent = session.get("recent_turns") or []
    recent.append({
        "user_query":   user_query,
        "final_answer": session["last_final_answer"],
        "last_reco":    session["last_reco"],
    })
    session["recent_turns"] = recent[-_MAX_RECENT_TURNS:]

    state["session_memory"] = session
    logger.info(
        "세션 메모리 갱신 — 추천 식당 %d개, 최근 턴 %d개",
        len(session["last_reco"]),
        len(session["recent_turns"]),
    )
