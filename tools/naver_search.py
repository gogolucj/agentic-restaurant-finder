"""네이버 검색 API 래퍼 모듈.

제공 함수:
    search_blog: 네이버 블로그 검색 — 맛집 리뷰·가격 포스팅 조회

환경변수:
    NAVER_CLIENT_ID    : Naver Developers에서 발급한 Client ID
    NAVER_CLIENT_SECRET: Naver Developers에서 발급한 Client Secret

발급 방법:
    1. https://developers.naver.com → 애플리케이션 등록
    2. 사용 API: 검색(블로그) 선택
    3. Client ID / Client Secret 복사 후 .env에 저장
"""

import os
import re

import requests

_BLOG_SEARCH_URL = "https://openapi.naver.com/v1/search/blog.json"


def _headers() -> dict[str, str]:
    """네이버 API 인증 헤더를 반환한다.

    Raises:
        RuntimeError: 환경변수 미설정 시.
    """
    client_id     = os.getenv("NAVER_CLIENT_ID")
    client_secret = os.getenv("NAVER_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise RuntimeError(
            "NAVER_CLIENT_ID / NAVER_CLIENT_SECRET 환경변수가 설정되지 않았습니다."
        )
    return {
        "X-Naver-Client-Id":     client_id,
        "X-Naver-Client-Secret": client_secret,
    }


def _strip_html(text: str) -> str:
    """HTML 태그와 엔티티를 제거한 순수 텍스트를 반환한다."""
    text = re.sub(r"<[^>]+>", "", text)
    return (
        text.replace("&amp;", "&")
            .replace("&lt;",  "<")
            .replace("&gt;",  ">")
            .replace("&quot;", '"')
            .strip()
    )


def search_blog(query: str, display: int = 5, sort: str = "sim") -> list[dict]:
    """네이버 블로그에서 맛집 리뷰 포스팅을 검색한다.

    Args:
        query  : 검색 키워드 (예: "홍대 연탄구이 맛집 리뷰").
        display: 반환할 결과 수 (최대 100).
        sort   : 정렬 기준. "sim"=정확도순, "date"=최신순.

    Returns:
        블로그 포스팅 목록.
        각 항목: title, description, link, bloggername, postdate
    """
    res = requests.get(
        _BLOG_SEARCH_URL,
        headers=_headers(),
        params={"query": query, "display": display, "sort": sort},
        timeout=10,
    )
    res.raise_for_status()

    return [
        {
            "title":       _strip_html(item.get("title", "")),
            "description": _strip_html(item.get("description", "")),
            "link":        item.get("link", ""),
            "bloggername": item.get("bloggername", ""),
            "postdate":    item.get("postdate", ""),
        }
        for item in res.json().get("items", [])
    ]
