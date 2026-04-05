"""에이전트 파이프라인의 공유 상태 정의 모듈."""

from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    """멀티 에이전트 파이프라인 전체에서 공유하는 상태.

    모든 노드는 이 상태를 읽고 필요한 필드만 갱신하여 반환한다.
    MemorySaver가 동일 thread_id 내에서 상태 전체를 영속화(persist)한다.
    total=False 설정으로 모든 필드를 선택적으로 처리한다.
    """

    # ── 입력 ──────────────────────────────────────────────────────────────
    user_query: str             # 사용자 원문 질문

    # ── 플래닝 ────────────────────────────────────────────────────────────
    core_plan: str              # coordinator가 수립한 고수준 계획
    subtask: str                # planner가 결정한 이번 턴 세부 태스크
    tool_mode: str              # planner가 선택한 실행 모드 (restaurant / review / mixed)

    # ── 실행 ──────────────────────────────────────────────────────────────
    tool_trace: str             # search_agent 도구 실행 결과 누적 문자열

    # ── 출력 ──────────────────────────────────────────────────────────────
    draft_answer: str           # supervisor가 생성한 답변 초안
    final_answer: str           # evaluator 승인 후 확정된 최종 답변

    # ── 평가·루프 제어 ────────────────────────────────────────────────────
    eval_feedback: str          # evaluator 피드백 메시지
    needs_revision: bool        # 재수정 필요 여부 플래그
    loop_count: int             # 현재 재시도 횟수 (최대 2회)

    # ── 세션 메모리 ───────────────────────────────────────────────────────
    session_memory: dict[str, Any]  # 멀티 턴 대화 맥락 보존

    # ── 사고 추적 ─────────────────────────────────────────────────────────
    # 각 노드의 think·tool_call·tool_result 이벤트를 순서대로 누적한다.
    # 항목 형식: {"node": str, "type": "think"|"tool_call"|"tool_result", ...}
    thinking_trace: list[dict[str, Any]]
