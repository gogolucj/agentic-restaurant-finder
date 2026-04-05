"""프롬프트 템플릿 로더 모듈."""

import os
import re
from datetime import datetime
from typing import Optional


def apply_prompt_template(
    prompt_name: str,
    context: Optional[dict[str, str]] = None,
) -> str:
    """prompts/ 디렉토리의 .md 파일을 읽어 변수를 치환하고 반환한다.

    JSON 예시 내 중괄호({})와의 충돌을 피하기 위해
    정규식으로 {VARIABLE_NAME} 형식만 선택적으로 치환한다.

    Args:
        prompt_name: 로드할 프롬프트 파일명 (확장자 제외).
                     예) "coordinator" → prompts/coordinator.md
        context    : 추가 치환 변수 딕셔너리.
                     예) {"USER_REQUEST": "홍대 맛집"}

    Returns:
        변수가 치환된 프롬프트 문자열.

    Raises:
        FileNotFoundError: 해당 프롬프트 파일이 없는 경우.
    """
    path = os.path.join(os.path.dirname(__file__), f"{prompt_name}.md")
    with open(path, encoding="utf-8") as f:
        template = f.read()

    # 기본 변수: 현재 시각 자동 주입
    variables: dict[str, str] = {
        "CURRENT_TIME": datetime.now().strftime("%a %b %d %Y %H:%M:%S %z"),
    }
    if context:
        variables.update(context)

    # {VARIABLE_NAME} 형식만 치환 (JSON 중괄호는 건드리지 않음)
    for key, value in variables.items():
        template = re.sub(r"\{\s*" + re.escape(key) + r"\s*\}", str(value), template)

    return template
