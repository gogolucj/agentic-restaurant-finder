"""Naver Local Search API 클라이언트 모듈 (ETL 전용).

음식점 데이터 수집에 사용한다.
NAVER_CLIENT_ID / NAVER_CLIENT_SECRET은 블로그 검색과 동일한 키를 사용한다.

## 좌표 변환

Naver Local Search API는 좌표를 KATEC 기반 정수로 반환한다.
- mapx: 경도(longitude) × 1e7
- mapy: 위도(latitude) × 1e7

1e7로 나누면 WGS84 좌표계로 변환된다.

## 제한사항

- 요청당 최대 5개 결과 (display ≤ 5)
- start 파라미터로 페이지네이션 (start=1, 6, 11, ...)
"""

import hashlib
import os
import re
from typing import Any

import requests

_LOCAL_SEARCH_URL = "https://openapi.naver.com/v1/search/local.json"

# Naver 카테고리명 → ES cuisines 필드 값 매핑
_CATEGORY_TO_CUISINE: dict[str, str] = {
    "한식":    "Korean",
    "고기":    "Korean",
    "분식":    "Korean",
    "일식":    "Japanese",
    "중식":    "Chinese",
    "양식":    "Western",
    "이탈리안": "Italian",
    "멕시칸":  "Mexican",
    "태국":    "Thai",
    "인도":    "Indian",
    "프랑스":  "French",
    "패스트푸드": "FastFood",
    "해산물":  "Seafood",
    "채식":    "Vegetarian",
}


def _headers() -> dict[str, str]:
    """Naver API 인증 헤더를 반환한다.

    Raises:
        RuntimeError: 환경변수 미설정 시.
    """
    client_id     = os.getenv("NAVER_CLIENT_ID")
    client_secret = os.getenv("NAVER_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise RuntimeError("NAVER_CLIENT_ID / NAVER_CLIENT_SECRET 환경변수가 설정되지 않았습니다.")
    return {
        "X-Naver-Client-Id":     client_id,
        "X-Naver-Client-Secret": client_secret,
    }


def _strip_html(text: str) -> str:
    """HTML 태그를 제거한 순수 텍스트를 반환한다."""
    return re.sub(r"<[^>]+>", "", text).strip()


def _infer_cuisine(category: str) -> str:
    """Naver 카테고리명에서 cuisine 값을 추론한다.

    예) "음식점>한식>삼겹살" → "Korean"
    """
    for keyword, cuisine in _CATEGORY_TO_CUISINE.items():
        if keyword in category:
            return cuisine
    return "Korean"


def _parse_place(raw: dict[str, Any]) -> dict[str, Any]:
    """Naver API 응답 단건을 정규화된 딕셔너리로 변환한다.

    mapx/mapy를 1e7로 나눠 WGS84 좌표로 변환한다.
    """
    name    = _strip_html(raw.get("title", ""))
    address = raw.get("roadAddress") or raw.get("address", "")

    # 안정적 ID 생성 (Naver는 고유 ID 미제공)
    place_id = hashlib.md5(f"{name}{address}".encode()).hexdigest()[:16]

    try:
        longitude = int(raw.get("mapx", 0)) / 1e7
        latitude  = int(raw.get("mapy", 0)) / 1e7
    except (ValueError, TypeError):
        longitude = None
        latitude  = None

    category = raw.get("category", "")
    return {
        "id":            place_id,
        "place_name":    name,
        "category_name": category,
        "cuisines":      _infer_cuisine(category),
        "phone":         raw.get("telephone", ""),
        "address":       raw.get("address", ""),
        "road_address":  raw.get("roadAddress", ""),
        "latitude":      latitude,
        "longitude":     longitude,
        "place_url":     raw.get("link", ""),
    }


def search_by_keyword(
    query: str,
    display: int = 5,
    start: int = 1,
    sort: str = "random",
) -> dict[str, Any]:
    """키워드로 장소를 검색한다.

    Args:
        query  : 검색 키워드 (예: "홍대 삼겹살").
        display: 반환 결과 수 (최대 5).
        start  : 페이지네이션 시작 위치 (1, 6, 11, ...).
        sort   : 정렬 기준. "random"=정확도순, "comment"=리뷰수순.

    Returns:
        {"places": [...], "meta": {"total_count": int, "is_end": bool}} 형식.
    """
    params = {"query": query, "display": display, "start": start, "sort": sort}
    res = requests.get(_LOCAL_SEARCH_URL, headers=_headers(), params=params, timeout=10)
    res.raise_for_status()
    data = res.json()

    total = data.get("total", 0)
    return {
        "places": [_parse_place(p) for p in data.get("items", [])],
        "meta": {
            "total_count": total,
            "is_end": (start + display - 1) >= total,
        },
    }
