"""CLI 진입점.

## 사용 방법

```bash
# 단일 질문 (동기)
python main.py --query "홍대 삼겹살 맛집 추천해줘"

# 스트리밍 멀티 턴 채팅
python main.py --stream

# 기존 세션 이어서 대화
python main.py --stream --session <session_id>
```
"""

import argparse
import asyncio
from uuid import uuid4

from dotenv import load_dotenv

load_dotenv()

from agent.graph import build_graph  # noqa: E402 (load_dotenv 이후 import)

# 그래프를 전역에서 한 번만 생성
_graph = build_graph()


def _make_config(session_id: str) -> dict:
    """LangGraph `thread_id` 설정을 생성한다."""
    return {"configurable": {"thread_id": session_id}}


# ── 단일 실행 모드 ────────────────────────────────────────────────────────


def run_once(user_query: str, session_id: str | None = None) -> None:
    """질문 하나를 동기 방식으로 처리하고 최종 답변을 출력한다.

    Args:
        user_query: 사용자 질문.
        session_id: 세션 ID. 없으면 새로 생성.
    """
    session_id = session_id or f"run-{uuid4()}"
    final_state = _graph.invoke(
        {"user_query": user_query},
        config=_make_config(session_id),
    )

    print(f"\n=== 최종 답변 (session={session_id}) ===\n")
    print(final_state.get("final_answer", "답변을 생성하지 못했습니다."))
    print(f"\n[session_id] {session_id}")


# ── 스트리밍 채팅 모드 ────────────────────────────────────────────────────


async def chat_streaming(
    initial_query: str | None = None,
    session_id: str | None = None,
) -> None:
    """비동기 스트리밍으로 멀티 턴 대화를 처리한다.

    동일 `session_id`를 유지해 `MemorySaver` 기반 세션 상태를 이어간다.

    Args:
        initial_query: 첫 번째 턴에 사용할 질문 (CLI `--query` 값).
        session_id   : 세션 ID. 없으면 새로 생성.
    """
    session_id = session_id or f"stream-{uuid4()}"
    print(f"=== 한국 맛집 추천 채팅 시작 (session={session_id}) ===")
    print("종료하려면 '/exit' 입력\n")

    user_query = initial_query
    first_turn = True

    while True:
        if not first_turn:
            try:
                user_query = input("\n질문: ").strip()
            except EOFError:
                print("\n[입력 스트림 종료 — 채팅 종료]")
                break

        if not user_query or user_query.lower() in ("/exit", "exit", "quit"):
            print("\n[채팅 종료]")
            break

        print(f"\n=== 처리 중 ===\n[질문] {user_query}\n")

        async for event in _graph.astream(
            {"user_query": user_query},
            config=_make_config(session_id),
        ):
            for node_name, node_state in event.items():
                final_answer = node_state.get("final_answer")
                if final_answer:
                    print("\n--- [최종 답변] ---")
                    print(final_answer[:2000])

        print("\n=== 완료 ===")
        first_turn = False

    print(f"\n=== 채팅 종료 (session={session_id}) ===")


# ── CLI 진입 ──────────────────────────────────────────────────────────────


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="한국 맛집 추천 AI 에이전트")
    parser.add_argument("--query", type=str, help="사용자 질문")
    parser.add_argument("--stream", action="store_true", help="스트리밍 채팅 모드")
    parser.add_argument("--session", type=str, default=None, help="세션 ID (이어서 대화할 때 사용)")
    args = parser.parse_args()

    if args.stream:
        asyncio.run(chat_streaming(args.query, args.session))
    else:
        if not args.query:
            raise SystemExit("--query 는 non-stream 모드에서 필수입니다.")
        run_once(args.query, args.session)
