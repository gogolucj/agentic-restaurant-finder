"""LangGraph 파이프라인 노드 구현 모듈.

파이프라인 흐름:
    coordinator → planner → search_agent → supervisor → evaluator → final_output

각 노드는 AgentState를 받아 필요한 필드를 갱신하고 반환한다.
coordinator ~ evaluator 사이에서 품질 평가 후 최대 2회 재시도가 가능하다.
"""

import json
import logging
import os
import re

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.prebuilt import create_react_agent

from agent.llm import get_llm
from prompts.template import apply_prompt_template
from tools.agent_tools import budget_check_tool, distance_tool, es_search_tool, naver_review_tool

from .memory import update_session_memory
from .state import AgentState

logger = logging.getLogger(__name__)


# ── LLM 및 서브 에이전트 싱글턴 ──────────────────────────────────────────────
# 모듈 로드 시 한 번만 생성해 재사용한다.

_llm = get_llm(model_name=os.getenv("LLM_MODEL", "openai/gpt-4o-mini"))

# ReAct 패턴으로 4가지 도구를 자율 선택·실행하는 서브 에이전트
_search_agent = create_react_agent(
    _llm,
    [es_search_tool, naver_review_tool, budget_check_tool, distance_tool],
)


# ── 사고 추적 헬퍼 ────────────────────────────────────────────────────────────


def _extract_think(content: str) -> tuple[str, str]:
    """LLM 응답에서 <think>...</think> 블록을 분리한다.

    Returns:
        (thinking_text, clean_content) — thinking_text는 빈 문자열일 수 있다.
    """
    pattern = re.compile(r"<think>(.*?)</think>", re.DOTALL)
    thinking = "\n".join(p.strip() for p in pattern.findall(content) if p.strip())
    clean = pattern.sub("", content).strip()
    return thinking, clean


def _append_think(state: AgentState, node: str, content: str) -> None:
    """LLM 응답의 <think> 블록을 thinking_trace에 추가한다."""
    thinking, _ = _extract_think(content)
    if not thinking:
        return
    trace = state.get("thinking_trace") or []
    trace.append({"node": node, "type": "think", "content": thinking})
    state["thinking_trace"] = trace


def _call_llm(system: str, human: str, state: AgentState, node: str) -> str:
    """LLM을 호출하고 <think> 분리 후 응답 텍스트를 반환한다.

    Args:
        system : 시스템 프롬프트.
        human  : 사용자 메시지.
        state  : 사고 추적을 기록할 AgentState.
        node   : thinking_trace에 기록할 노드 이름.

    Returns:
        <think> 블록이 제거된 LLM 응답 텍스트.
    """
    resp = _llm.invoke([SystemMessage(content=system), HumanMessage(content=human)])
    _append_think(state, node, resp.content)
    _, clean = _extract_think(resp.content)
    return clean.strip() or resp.content.strip()


# ── 세션 맥락 빌더 ────────────────────────────────────────────────────────────


def _build_session_context(session: dict) -> str:
    """session_memory에서 이전 대화 맥락을 문자열로 구성한다.

    이전 추천 식당 목록(last_reco)과 직전 답변 요약(last_final_answer)을 포함한다.
    coordinator·planner·search_agent에 전달해 후속 질문 시 맥락을 유지한다.
    """
    if not session:
        return ""

    lines = ["\n[이전 대화 맥락]"]

    last_reco = session.get("last_reco") or []
    if last_reco:
        lines.append("이전 추천 식당:")
        lines.extend(f"  [{r['index']}] {r['name']}" for r in last_reco)

    last_answer = session.get("last_final_answer") or ""
    if last_answer:
        lines.append(f"\n이전 답변 요약:\n{last_answer[:500]}")

    return "\n".join(lines)


# ── Coordinator ───────────────────────────────────────────────────────────────


def coordinator_node(state: AgentState) -> AgentState:
    """사용자 질문과 이전 피드백을 분석해 고수준 계획(core_plan)을 수립한다.

    새 턴 시작(loop_count == 0) 시 이전 턴의 final_answer·draft_answer를 초기화해
    MemorySaver에 저장된 stale 데이터가 스트리밍 중 노출되지 않도록 한다.
    재시도 시 eval_feedback를 반영해 개선된 계획을 수립한다.
    """
    loop = state.get("loop_count", 0)

    # 새 턴 시작 시 이전 턴 결과 초기화
    if loop == 0:
        state["thinking_trace"] = []
        state["final_answer"]   = ""
        state["draft_answer"]   = ""

    human = f"[사용자 질문]\n{state['user_query']}\n"
    if loop > 0 and state.get("eval_feedback"):
        human += f"\n[이전 평가 피드백]\n{state['eval_feedback']}\n"
    human += _build_session_context(state.get("session_memory", {}))

    system = (
        f"{apply_prompt_template('coordinator')}\n\n"
        "너는 한국 맛집 추천 AI의 코어 플래너야.\n"
        "사용자 질문을 읽고 한국 음식점 탐색을 위한 고수준 계획을 한국어로 작성해줘.\n"
        "이전 평가 피드백이 있다면 그 부분을 보완하는 방향으로 계획을 세워.\n"
        "계획만 작성하고 최종 답변은 완성하지 마."
    )

    try:
        plan = _call_llm(system, human, state, "coordinator")
    except Exception as e:
        logger.error("coordinator LLM 실패 — fallback 사용: %s", e)
        plan = state["user_query"]

    state["core_plan"] = plan
    logger.info("coordinator 완료: %.200s", plan)
    return state


# ── Planner ───────────────────────────────────────────────────────────────────

_VALID_MODES = {"restaurant", "review", "mixed"}


def planner_node(state: AgentState) -> AgentState:
    """core_plan을 기반으로 이번 턴의 subtask와 tool_mode를 결정한다.

    이전 대화 맥락도 함께 전달해 후속 질문 시 적절한 모드를 선택하도록 한다.
    """
    human = (
        f"[사용자 질문]\n{state['user_query']}\n\n"
        f"[코어 계획]\n{state.get('core_plan', '')}"
        + _build_session_context(state.get("session_memory", {}))
    )
    system = (
        f"{apply_prompt_template('planner', {'USER_REQUEST': state['user_query']})}\n\n"
        "너는 한국 맛집 추천 AI의 세부 플래너야.\n"
        "코어 계획과 사용자 질문을 보고 이번 턴의 서브태스크와 tool_mode를 결정해.\n\n"
        "tool_mode 선택지:\n"
        "  restaurant : 맛집·장소 추천\n"
        "  review     : 리뷰·후기 요약\n"
        "  mixed      : 복합 모드\n\n"
        "반드시 아래 JSON 형식으로만 답변하세요:\n"
        '{"tool_mode": "restaurant", "subtask": "서브태스크 설명"}'
    )

    try:
        raw = _call_llm(system, human, state, "planner")
    except Exception as e:
        logger.error("planner LLM 실패: %s", e)
        raw = '{"tool_mode": "mixed", "subtask": ""}'

    tool_mode, subtask = _parse_planner_response(raw)
    state["tool_mode"] = tool_mode
    state["subtask"]   = subtask
    logger.info("planner 결정 — mode: %s, subtask: %.100s", tool_mode, subtask)
    return state


def _parse_planner_response(raw: str) -> tuple[str, str]:
    """planner 응답에서 tool_mode와 subtask를 추출한다.

    정규식 → JSON 파싱 순으로 시도하며, 모두 실패하면 안전 기본값을 반환한다.
    """
    tool_mode, subtask = "mixed", ""

    # 정규식으로 1차 추출 시도
    m = re.search(r'"tool_mode"\s*:\s*["\']([^"\']+)["\']', raw, re.IGNORECASE)
    if m:
        tool_mode = m.group(1).strip().lower()

    m = re.search(r'"subtask"\s*:\s*["\']([^"\'\\]*(?:\\.[^"\'\\]*)*)["\']', raw, re.IGNORECASE | re.DOTALL)
    if not m:
        m = re.search(r'"subtask"\s*:\s*([^,}\n]+)', raw, re.IGNORECASE)
    if m:
        subtask = m.group(1).strip().strip("\"'")

    # JSON 파싱으로 2차 재시도
    if not subtask or tool_mode not in _VALID_MODES:
        try:
            json_match = re.search(r"\{.*?\}", raw, re.DOTALL)
            if json_match:
                data      = json.loads(json_match.group(0))
                tool_mode = str(data.get("tool_mode", tool_mode)).strip().lower()
                subtask   = str(data.get("subtask", subtask)).strip()
        except (json.JSONDecodeError, Exception):
            pass

    # 유효하지 않은 값 보정
    if tool_mode not in _VALID_MODES:
        tool_mode = "mixed"
    if not subtask:
        subtask = raw.strip()

    return tool_mode, subtask


# ── Search Agent ──────────────────────────────────────────────────────────────


def search_agent_node(state: AgentState) -> AgentState:
    """ReAct 패턴으로 4가지 도구를 자율 선택해 검색·리뷰·거리 정보를 수집한다.

    사용 도구:
        es_search_tool    : ES 하이브리드 검색 (음식점 목록·좌표)
        naver_review_tool : 네이버 블로그 리뷰·가격 정보
        budget_check_tool : 1인 예산 적합 여부 판단
        distance_tool     : 사용자 위치 기준 거리·도보 시간

    이전 대화 맥락(last_reco)을 함께 전달해 후속 질문 시에도
    올바른 식당을 대상으로 검색하도록 한다.
    """
    session = state.get("session_memory", {})
    human = (
        f"[사용자 질문]\n{state['user_query']}\n\n"
        f"[코어 계획]\n{state.get('core_plan', '')}\n\n"
        f"[서브태스크]\n{state.get('subtask', '')}\n\n"
        + _build_session_context(session)
        + "\n\n위 정보를 바탕으로 적절한 도구를 선택해 한국 음식점을 검색해줘."
        + "\n이전 대화 맥락의 식당이 언급된 경우, 반드시 해당 식당을 기준으로 검색해."
    )

    result = _search_agent.invoke({
        "messages": [
            ("system", apply_prompt_template("search_agent")),
            ("user", human),
        ],
    })

    # ReAct 메시지에서 사고·툴 호출·툴 결과를 추출해 thinking_trace에 누적
    trace: list[dict] = state.get("thinking_trace") or []
    react_parts: list[str] = []

    for msg in result["messages"]:
        content    = str(getattr(msg, "content", "") or "")
        tool_calls = getattr(msg, "tool_calls", None) or []
        msg_name   = getattr(msg, "name", None)  # ToolMessage에만 존재

        if tool_calls:
            # AI가 도구 호출을 결정한 메시지
            think, _ = _extract_think(content)
            if think:
                trace.append({"node": "search_agent", "type": "think", "content": think})
            for tc in tool_calls:
                trace.append({
                    "node": "search_agent",
                    "type": "tool_call",
                    "tool": tc.get("name", ""),
                    "args": tc.get("args", {}),
                })
                react_parts.append(
                    f"🔧 [{tc.get('name', '')}] 호출\n"
                    + json.dumps(tc.get("args", {}), ensure_ascii=False, indent=2)
                )
        elif msg_name:
            # 도구 실행 결과 메시지 (ToolMessage)
            result_text = content[:800]
            trace.append({"node": "search_agent", "type": "tool_result", "tool": msg_name, "content": result_text})
            react_parts.append(f"📤 [{msg_name}] 결과\n{result_text}")
        elif content:
            # 최종 AI 응답
            think, _ = _extract_think(content)
            if think:
                trace.append({"node": "search_agent", "type": "think", "content": think})

    state["thinking_trace"] = trace

    # 마지막 메시지에서 최종 텍스트 추출
    final_text = result["messages"][-1].content or ""
    _, clean   = _extract_think(final_text)
    state["tool_trace"] = (
        "\n\n---\n\n".join(react_parts) if react_parts
        else f"[Search Agent 결과]\n{clean}"
    )
    logger.info("search_agent 완료 — trace 항목: %d개", len(trace))
    return state


# ── Supervisor ────────────────────────────────────────────────────────────────


def supervisor_node(state: AgentState) -> AgentState:
    """tool_trace 결과를 종합해 사용자 답변 초안(draft_answer)을 작성한다."""
    system = apply_prompt_template("supervisor")
    human = (
        "다음 정보를 바탕으로 사용자에게 보여줄 한국 음식점 추천 답변 초안을 작성해줘.\n\n"
        f"[사용자 질문]\n{state['user_query']}\n\n"
        f"[코어 계획]\n{state.get('core_plan', '')}\n\n"
        f"[서브태스크]\n{state.get('subtask', '')}\n\n"
        f"[툴 실행 결과]\n{state.get('tool_trace', '')}\n\n"
        "지침:\n"
        "1. 검색 결과에 있는 식당만 언급한다.\n"
        "2. 가격·리뷰·거리 정보가 있으면 반드시 포함한다.\n"
        "3. 사용자가 이해하기 쉽게 단계적으로 설명한다."
    )

    try:
        draft = _call_llm(system, human, state, "supervisor")
    except Exception as e:
        logger.error("supervisor LLM 실패: %s", e)
        draft = f"답변 생성 중 오류가 발생했습니다.\n\n질문: {state['user_query']}"

    state["draft_answer"] = draft
    logger.info("supervisor 초안 완료: %d자", len(draft))
    return state


# ── Evaluator ─────────────────────────────────────────────────────────────────


def evaluator_node(state: AgentState) -> AgentState:
    """draft_answer 품질을 평가하고, 통과 시 final_answer로 확정한다.

    최대 2회 재시도 이후에는 강제로 통과 처리한다.
    """
    system = (
        f"{apply_prompt_template('evaluator')}\n\n"
        "너는 한국 음식점 추천 답변 평가자야.\n"
        "아래 질문과 초안 답변을 보고 답변이 충분한지 평가해.\n"
        "작은 표현 문제는 무시하고 정보가 정확히 반영되었으면 통과시켜.\n"
        "반드시 아래 JSON 형식으로만 답해:\n"
        '{"needs_revision": true/false, "feedback": "부족한 부분 설명"}'
    )
    human = (
        f"[사용자 질문]\n{state['user_query']}\n\n"
        + _build_session_context(state.get("session_memory", {}))
        + f"\n[초안 답변]\n{state.get('draft_answer', '')}"
    )

    try:
        raw = _call_llm(system, human, state, "evaluator")
        needs_revision, feedback = _parse_eval_response(raw)
    except Exception as e:
        logger.error("evaluator LLM 실패: %s", e)
        needs_revision, feedback = False, f"평가 중 오류 발생: {e}"

    # 최대 루프 횟수(2회) 초과 시 강제 통과
    loop = state.get("loop_count", 0) + 1
    if loop >= 2:
        needs_revision = False

    state["loop_count"]     = loop
    state["needs_revision"] = needs_revision
    state["eval_feedback"]  = feedback

    if not needs_revision:
        state["final_answer"] = state.get("draft_answer", "")
        logger.info("evaluator: 통과 확정 (loop=%d)", loop)
    else:
        logger.info("evaluator: 재수정 요청 — %.200s", feedback)

    return state


def _parse_eval_response(raw: str) -> tuple[bool, str]:
    """evaluator 응답에서 needs_revision과 feedback을 추출한다.

    JSON 파싱 실패 시 자동 통과(False, 빈 피드백)를 반환한다.
    """
    try:
        m = re.search(r"\{.*?\}", raw, re.DOTALL)
        if m:
            data = json.loads(m.group(0))
            return bool(data.get("needs_revision", False)), data.get("feedback", "")
    except (json.JSONDecodeError, Exception):
        pass
    logger.warning("evaluator JSON 파싱 실패 — 자동 통과 처리")
    return False, "파싱 실패로 현재 답변을 그대로 사용."


# ── Final Output ──────────────────────────────────────────────────────────────


def final_output_node(state: AgentState) -> AgentState:
    """final_answer를 가독성 좋게 포맷팅하고 세션 메모리를 갱신한다."""
    if not state.get("final_answer"):
        logger.warning("final_answer가 없음.")
        return state

    system = apply_prompt_template("final_output")
    human = (
        f"[사용자 질문]\n{state['user_query']}\n\n"
        f"[원본 답변]\n{state['final_answer']}\n\n"
        "사용자 질문과 직접 관련된 정보만 포함해 답변을 정리해줘."
    )

    try:
        clean = _call_llm(system, human, state, "final_output")
        if clean:
            state["final_answer"] = clean
    except Exception as e:
        logger.error("final_output 포맷팅 실패: %s", e)

    update_session_memory(state)
    logger.info("final_output 완료.")
    return state
