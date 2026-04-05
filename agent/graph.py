"""LangGraph StateGraph 조립 및 컴파일 모듈.

파이프라인 구조:
    coordinator → planner → search_agent → supervisor → evaluator → final_output → END
                                                              ↑              │
                                                              └── (재시도) ──┘

사용 방법:
    graph = build_graph()
    result = graph.invoke(
        {"user_query": "홍대 삼겹살 맛집 추천"},
        config={"configurable": {"thread_id": "sess-1"}},
    )
"""

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph

from .nodes import (
    coordinator_node,
    evaluator_node,
    final_output_node,
    planner_node,
    search_agent_node,
    supervisor_node,
)
from .router import eval_router
from .state import AgentState


def build_graph():
    """노드·엣지를 조립하고 MemorySaver를 적용해 컴파일된 그래프를 반환한다.

    MemorySaver를 체크포인터로 사용해 동일 thread_id 내에서 세션 상태를 유지한다.

    Returns:
        컴파일 완료된 LangGraph StateGraph.
    """
    workflow = StateGraph(AgentState)

    # ── 노드 등록 ────────────────────────────────────────────────────────
    workflow.add_node("coordinator",  coordinator_node)   # 고수준 계획 수립
    workflow.add_node("planner",      planner_node)       # 세부 태스크 분해
    workflow.add_node("search_agent", search_agent_node)  # 도구 실행 (ReAct)
    workflow.add_node("supervisor",   supervisor_node)    # 답변 초안 작성
    workflow.add_node("evaluator",    evaluator_node)     # 품질 평가
    workflow.add_node("final_output", final_output_node)  # 최종 포맷팅

    # ── 엣지 연결 ────────────────────────────────────────────────────────
    workflow.set_entry_point("coordinator")

    workflow.add_edge("coordinator",  "planner")
    workflow.add_edge("planner",      "search_agent")
    workflow.add_edge("search_agent", "supervisor")
    workflow.add_edge("supervisor",   "evaluator")

    # evaluator 이후: 품질 부족 시 coordinator로 재시도, 통과 시 final_output으로 진행
    workflow.add_conditional_edges(
        "evaluator",
        eval_router,
        {"retry": "coordinator", "final_output": "final_output"},
    )

    workflow.add_edge("final_output", END)

    return workflow.compile(checkpointer=MemorySaver())
