"""Naver Local Search 기반 거리 계산 모듈.

## 동작 흐름

1. 장소명을 Naver Local Search로 검색해 좌표 획득
2. mapx/mapy (KATEC 정수) → WGS84 좌표 변환 (÷ 1e7)
3. Haversine 공식으로 식당 좌표까지 직선 거리 계산

## 환경변수

- NAVER_CLIENT_ID / NAVER_CLIENT_SECRET (블로그 검색과 동일)
"""

import math
import os

import requests

_LOCAL_SEARCH_URL = "https://openapi.naver.com/v1/search/local.json"


def geocode(location_name: str) -> tuple[float, float] | None:
    """장소명을 Naver Local Search로 위도·경도(WGS84)로 변환한다.

    Naver API의 mapx/mapy는 WGS84 좌표 × 1e7 정수값이므로
    1e7로 나눠 표준 좌표로 변환한다.

    Args:
        location_name: 변환할 장소명 (예: "홍대입구역", "강남구청").

    Returns:
        (위도, 경도) 튜플. 검색 결과 없으면 None.
    """
    client_id     = os.getenv("NAVER_CLIENT_ID")
    client_secret = os.getenv("NAVER_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise RuntimeError("NAVER_CLIENT_ID / NAVER_CLIENT_SECRET 환경변수가 설정되지 않았습니다.")

    res = requests.get(
        _LOCAL_SEARCH_URL,
        headers={
            "X-Naver-Client-Id":     client_id,
            "X-Naver-Client-Secret": client_secret,
        },
        params={"query": location_name, "display": 1},
        timeout=10,
    )
    res.raise_for_status()
    items = res.json().get("items", [])
    if not items:
        return None

    item = items[0]
    try:
        lat = int(item["mapy"]) / 1e7   # y = 위도
        lng = int(item["mapx"]) / 1e7   # x = 경도
        return lat, lng
    except (KeyError, ValueError, TypeError):
        return None


def haversine(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """두 WGS84 좌표 사이의 직선 거리를 킬로미터로 반환한다 (Haversine 공식).

    Args:
        lat1, lng1: 출발지 위도·경도.
        lat2, lng2: 도착지 위도·경도.

    Returns:
        두 지점 사이 거리 (km).
    """
    R = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lng = math.radians(lng2 - lng1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(d_lng / 2) ** 2
    )
    return R * 2 * math.asin(math.sqrt(a))
