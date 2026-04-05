"""OpenRouter 기반 LLM 클라이언트 생성 모듈.

환경변수:
    OPENROUTER_API_KEY      : OpenRouter에서 발급한 API 키 (필수)
    OPENROUTER_HTTP_REFERER : 대시보드 사용량 추적용 Referer 헤더 (선택)
    OPENROUTER_APP_NAME     : 대시보드 표시용 앱 식별자 (선택)

사용 예시:
    llm = get_llm("openai/gpt-4o-mini")
"""

import os
from typing import Optional

from langchain_openai import ChatOpenAI


def get_llm(
    model_name: str = "openai/gpt-4o-mini",
    temperature: float = 0.2,
    timeout: Optional[float] = 120.0,
) -> ChatOpenAI:
    """OpenRouter를 통한 LLM 클라이언트를 생성한다.

    Args:
        model_name : OpenRouter 모델 식별자.
                     예) "openai/gpt-4o", "anthropic/claude-3-opus"
        temperature: 응답 다양성 (0~1). 낮을수록 일관된 답변.
        timeout    : 요청 타임아웃(초). 무료 모델은 느릴 수 있으므로 여유 있게 설정.

    Returns:
        설정이 완료된 ChatOpenAI 인스턴스.

    Raises:
        RuntimeError: OPENROUTER_API_KEY 환경변수 미설정 시.
    """
    api_key = os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY 환경변수가 설정되지 않았습니다.")

    return ChatOpenAI(
        model=model_name,
        temperature=temperature,
        timeout=timeout,
        base_url="https://openrouter.ai/api/v1",
        api_key=api_key,
        default_headers={
            "HTTP-Referer": os.getenv("OPENROUTER_HTTP_REFERER", ""),
            "X-Title":      os.getenv("OPENROUTER_APP_NAME", "Korean Restaurant Finder"),
        },
    )
