"""LangGraph 조건부 엣지 라우팅 함수."""

from .state import AgentState


def eval_router(state: AgentState) -> str:
    """evaluator 이후 노드를 결정한다.

    needs_revision이 True이면 coordinator로 재시도하고,
    False이면 final_output으로 진행한다.

    최대 루프 횟수(2회) 초과 시 evaluator_node 내부에서
    needs_revision을 False로 강제 설정하므로 여기서는 단순 분기만 담당한다.
    """
    return "retry" if state.get("needs_revision", False) else "final_output"
