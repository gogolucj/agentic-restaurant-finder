"""LangGraph 기반 멀티 에이전트 파이프라인 패키지.

## 패키지 구성

| 모듈 | 역할 |
|------|------|
| `state`  | 파이프라인 전체에서 공유하는 `AgentState` 타입 정의 |
| `graph`  | StateGraph 조립 및 컴파일 |
| `nodes`  | 각 에이전트 노드 구현 |
| `router` | 조건부 엣지 라우팅 함수 |
| `memory` | 세션 단위 단기 메모리 관리 |

## 실행 흐름

```
coordinator → planner → [search / places / budget] → supervisor → evaluator
                                                                  ↓ 재수정 필요 시
                                                          (coordinator 재실행)
                                                                  ↓ 통과 시
                                                          final_output → END
```
"""
