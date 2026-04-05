"""FastAPI 기반 한국 맛집 추천 API 서버.

엔드포인트:
    GET  /             : 서버 상태 확인
    POST /query        : 동기 단일 응답
    POST /query/stream : SSE 스트리밍 응답

SSE 이벤트 타입:
    session_id    : 세션 ID 전달 (첫 번째 이벤트)
    node_start    : 노드 실행 시작
    node_update   : 노드 상태 업데이트 (중간 결과 포함)
    node_complete : 노드 실행 완료
    done          : 전체 완료
    error         : 오류 발생

실행 방법:
    uvicorn server:app --reload --port 8000
"""

import asyncio
import json
import logging
import os
import sys
import traceback
from uuid import uuid4

# 한글 로그 출력 시 ASCII 인코딩 오류 방지
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

load_dotenv()

logger = logging.getLogger(__name__)

from agent.graph import build_graph  # noqa: E402 (load_dotenv 이후 import)

# 앱 시작 시 그래프를 한 번만 생성해 재사용한다.
_graph = build_graph()

app = FastAPI(
    title="한국 맛집 추천 API",
    description="LangGraph 멀티 에이전트 기반 한국 음식점 추천 서비스",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 노드 이름 → 한글 표시명 매핑
_NODE_LABELS: dict[str, str] = {
    "coordinator":  "전략 수립",
    "planner":      "세부 계획",
    "search_agent": "맛집 검색",
    "supervisor":   "답변 초안 작성",
    "evaluator":    "품질 검토",
    "final_output": "최종 정리",
}


# ── 요청·응답 스키마 ──────────────────────────────────────────────────────────


class QueryRequest(BaseModel):
    """맛집 추천 요청 스키마."""

    user_query: str
    session_id: str | None = None

    model_config = {
        "json_schema_extra": {
            "example": {
                "user_query": "홍대 근처 삼겹살 맛집 추천해줘",
                "session_id": "unique-session-id-123",
            }
        }
    }


class QueryResponse(BaseModel):
    """맛집 추천 응답 스키마."""

    answer: str
    session_id: str


# ── 공통 헬퍼 ─────────────────────────────────────────────────────────────────


def _make_config(session_id: str) -> dict:
    """LangGraph thread_id 설정을 생성한다."""
    return {"configurable": {"thread_id": session_id}}


def _resolve_session(request: QueryRequest) -> str:
    """session_id가 없으면 새로 생성해 반환한다."""
    return request.session_id or f"session-{uuid4()}"


def _sse(payload: dict) -> bytes:
    """딕셔너리를 SSE 형식 바이트로 변환한다."""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


# ── 엔드포인트 ────────────────────────────────────────────────────────────────


@app.get("/")
async def health_check():
    """서버 상태를 확인한다."""
    return {"status": "ok", "service": "한국 맛집 추천 API", "docs": "/docs"}


@app.post("/query", response_model=QueryResponse)
async def query(request: QueryRequest):
    """사용자 쿼리를 받아 맛집 추천 답변을 동기적으로 반환한다.

    session_id를 유지하면 같은 세션 내에서 이전 대화 맥락이 보존된다.
    """
    session_id = _resolve_session(request)
    try:
        final_state = _graph.invoke(
            {"user_query": request.user_query},
            config=_make_config(session_id),
        )
        answer = final_state.get("final_answer", "답변을 생성하지 못했습니다.")
        return QueryResponse(answer=answer, session_id=session_id)
    except Exception as e:
        logger.error("POST /query 오류: %s", traceback.format_exc())
        from fastapi import HTTPException
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/query/stream")
async def query_stream(request: QueryRequest):
    """사용자 쿼리를 받아 SSE 스트리밍으로 실시간 답변을 반환한다.

    각 노드 실행 시작·완료·업데이트 이벤트를 순서대로 전송한다.
    node_update 이벤트의 data 필드에 노드별 중간 결과가 포함된다.
    """
    session_id = _resolve_session(request)

    async def event_generator():
        try:
            # 세션 ID를 첫 번째 이벤트로 전송
            yield _sse({"type": "session_id", "session_id": session_id})

            async for event in _graph.astream(
                {"user_query": request.user_query},
                config=_make_config(session_id),
            ):
                for node_name, node_state in event.items():
                    label = _NODE_LABELS.get(node_name, node_name)

                    yield _sse({"type": "node_start", "node": node_name, "message": f"🔄 {label} 실행 중..."})

                    # 노드별 중간 결과 필드 추출 (1500자 초과 시 생략)
                    data = {
                        key: (
                            val[:1500] + "\n...(생략)"
                            if isinstance(val, str) and len(val) > 1500
                            else val
                        )
                        for key in (
                            "core_plan", "subtask", "tool_mode",
                            "tool_trace", "draft_answer", "eval_feedback",
                            "final_answer",
                        )
                        if (val := node_state.get(key))
                    }

                    # 현재 노드의 thinking_trace 항목만 필터링해 포함
                    all_trace  = node_state.get("thinking_trace") or []
                    node_trace = [e for e in all_trace if e.get("node") == node_name]
                    if node_trace:
                        data["thinking_trace"] = node_trace

                    if data:
                        yield _sse({"type": "node_update", "node": node_name, "node_kr": label, "data": data})

                    yield _sse({"type": "node_complete", "node": node_name, "message": f"✅ {label} 완료"})
                    await asyncio.sleep(0.01)

            yield _sse({"type": "done", "session_id": session_id})

        except Exception as e:
            logger.error("SSE 스트리밍 오류: %s", traceback.format_exc())
            yield _sse({"type": "error", "error": str(e)})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control":    "no-cache",
            "Connection":       "keep-alive",
            "X-Accel-Buffering": "no",  # Nginx 버퍼링 비활성화
        },
    )
