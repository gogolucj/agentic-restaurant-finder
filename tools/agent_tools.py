"""LangChain 에이전트가 호출하는 도구(Tool) 모음.

각 도구는 실제 로직이 담긴 하위 모듈을 호출하며,
에이전트가 읽기 쉬운 한국어 문자열 형식으로 결과를 반환한다.

도구 목록:
    es_search_tool    : BM25 + Dense KNN 하이브리드로 음식점 검색
    naver_review_tool : 네이버 블로그에서 맛집 리뷰·가격 정보 조회
    budget_check_tool : 네이버 블로그 기반 1인 예산 적합 여부 판단
    distance_tool     : 사용자 위치에서 식당까지 직선 거리 계산
"""

import logging
import re
from typing import Any

from langchain_core.tools import tool

from .es_search import extract_cuisine_type, rrf_fusion, search_bm25, search_dense
from .naver_distance import geocode, haversine
from .naver_search import search_blog

logger = logging.getLogger(__name__)

# 한국어 가격 표현 패턴 (15,000원 / 15000원 / 2만원 / 1만5천원 / 8천원)
_PRICE_RE = re.compile(
    r"\d{1,3}(?:,\d{3})+원"   # 15,000원
    r"|\d{4,6}원"              # 15000원
    r"|\d+만\s*\d*천?\s*원?"   # 2만원, 1만5천원
    r"|\d+천\s*\d*백?\s*원?",  # 8천원
    re.UNICODE,
)


def _extract_prices(text: str) -> list[str]:
    """텍스트에서 가격 표현을 추출해 중복 없이 반환한다."""
    return list(dict.fromkeys(_PRICE_RE.findall(text)))


# ── ES 음식점 검색 도구 ───────────────────────────────────────────────────────


@tool
def es_search_tool(query: str, size: int = 5) -> str:
    """BM25·Dense KNN 하이브리드 검색으로 한국 음식점 목록을 반환한다.

    BM25(스파스)와 bge-m3(덴스) 결과를 RRF로 결합한 뒤
    음식 종류 필터를 적용해 상위 N개를 반환한다.

    Args:
        query: 검색 쿼리 (예: "홍대 삼겹살", "강남 한식").
        size : 반환할 식당 수 (기본값: 5).
    """
    try:
        cuisine_type, _ = extract_cuisine_type(query)

        sparse = _safe_search(search_bm25, query)
        dense  = _safe_search(search_dense, query)

        if not sparse and not dense:
            return (
                "⚠️ Elasticsearch 연결 실패: localhost:9200에 연결할 수 없습니다. "
                "다른 도구(naver_review_tool)를 사용하거나, "
                "검색 없이 가능한 정보로 답변하세요. 이 도구를 다시 호출하지 마세요."
            )

        fused = rrf_fusion(sparse, dense)

        # 음식 종류 필터 적용 — 일치하는 cuisines 필드가 있는 결과만 유지
        if cuisine_type:
            fused = [
                r for r in fused
                if cuisine_type.lower() in (r["source"].get("cuisines") or "").lower()
            ]
            if not fused:
                return f"{cuisine_type} 음식점을 찾을 수 없습니다."

        return _format_search_results(fused[:size])

    except Exception as e:
        logger.error("es_search_tool 실패: %s", e)
        return f"검색 중 오류 발생: {e}"


def _safe_search(fn, query: str, size: int = 10) -> list[dict]:
    """검색 함수를 호출하고 실패 시 빈 리스트를 반환한다.

    ES 미실행(ConnectionError)은 DEBUG 레벨로 처리해 로그 스팸을 방지한다.
    """
    try:
        return fn(query, size=size)
    except Exception as e:
        err = str(e)
        if "ConnectionError" in err or "Connection refused" in err:
            logger.debug("%s 연결 실패 (ES 미실행): %s", fn.__name__, err[:120])
        else:
            logger.warning("%s 검색 실패 (계속 진행): %s", fn.__name__, e)
        return []


def _format_search_results(results: list[dict[str, Any]]) -> str:
    """검색 결과를 에이전트가 읽기 쉬운 문자열로 포맷팅한다."""
    lines = ["[맛집 검색 결과]"]
    for i, r in enumerate(results, start=1):
        s        = r["source"]
        name     = s.get("restaurant_name") or s.get("name") or "이름 없음"
        city     = s.get("city") or ""
        locality = s.get("locality_verbose") or s.get("locality") or ""
        cuisines = s.get("cuisines") or "정보 없음"
        address  = s.get("address") or ""
        rating   = s.get("aggregate_rating") or s.get("rating") or "N/A"
        votes    = s.get("votes") or "0"
        lat      = s.get("latitude") or "?"
        lng      = s.get("longitude") or "?"

        loc_str = f", {locality}" if locality else ""
        lines.append(
            f"[{i}] {name} ({city}{loc_str})\n"
            f"- 🍽️  요리: {cuisines}\n"
            f"- 📍 주소: {address}\n"
            f"- ⭐ 평점: {rating}점 ({votes}표)\n"
            f"- 🗺️  좌표: ({lat}, {lng})"
        )
    return "\n\n".join(lines)


# ── 네이버 리뷰 도구 ──────────────────────────────────────────────────────────


@tool
def naver_review_tool(restaurant_name: str) -> str:
    """네이버 블로그에서 특정 식당의 리뷰 포스팅을 검색한다.

    리뷰 텍스트에서 가격 정보가 발견되면 함께 반환한다.

    Args:
        restaurant_name: 리뷰를 조회할 식당명 (예: "홍대 연탄구이").
    """
    try:
        posts = search_blog(query=f"{restaurant_name} 맛집 리뷰", display=5)
        if not posts:
            return f"'{restaurant_name}' 관련 블로그 리뷰를 찾을 수 없습니다."

        lines: list[str] = [f"[{restaurant_name} 블로그 리뷰]"]
        all_prices: list[str] = []

        for i, p in enumerate(posts, start=1):
            prices = _extract_prices(p["title"] + " " + p["description"])
            all_prices.extend(prices)
            price_str = f"\n- 💰 언급 가격: {', '.join(prices)}" if prices else ""
            lines.append(
                f"[{i}] {p['title']}\n"
                f"- 작성자: {p['bloggername']} ({p['postdate']})\n"
                f"- 요약: {p['description'][:150]}"
                f"{price_str}"
            )

        # 전체 리뷰에서 언급된 가격 요약을 최상단에 삽입
        if all_prices:
            unique = list(dict.fromkeys(all_prices))
            lines.insert(1, f"💰 리뷰에서 언급된 가격: {', '.join(unique)}")

        return "\n\n".join(lines)

    except Exception as e:
        logger.error("naver_review_tool 실패: %s", e)
        return f"리뷰 조회 중 오류 발생: {e}"


# ── 예산 체크 도구 ────────────────────────────────────────────────────────────


@tool
def budget_check_tool(restaurant_name: str, budget_per_person: int) -> str:
    """식당의 가격대를 네이버 블로그에서 조회해 1인 예산 적합 여부를 판단한다.

    naver_review_tool과 달리 가격 정보에 특화된 검색을 수행한다.
    사용자가 예산을 언급했을 때 사용한다.

    Args:
        restaurant_name   : 가격을 조회할 식당명 (예: "홍대 연탄구이").
        budget_per_person : 1인 예산 (원 단위, 예: 15000).
    """
    try:
        posts = search_blog(query=f"{restaurant_name} 메뉴 가격", display=5)
        if not posts:
            return f"'{restaurant_name}' 가격 정보를 찾을 수 없습니다."

        all_prices: list[str] = []
        for p in posts:
            all_prices.extend(_extract_prices(p["title"] + " " + p["description"]))

        unique_prices = list(dict.fromkeys(all_prices))
        if not unique_prices:
            return f"'{restaurant_name}' 블로그 리뷰에서 가격 정보를 찾을 수 없습니다."

        numeric = [v for p in unique_prices if (v := _to_int(p)) is not None]
        avg     = int(sum(numeric) / len(numeric)) if numeric else None

        lines = [
            f"[{restaurant_name} 예산 체크]",
            f"- 1인 예산: {budget_per_person:,}원",
            f"- 블로그 언급 가격: {', '.join(unique_prices)}",
        ]
        if avg:
            fit = "✅ 예산 적합" if avg <= budget_per_person else "❌ 예산 초과"
            lines.append(f"- 평균 추정 가격: {avg:,}원")
            lines.append(f"- 판정: {fit} (평균 {avg:,}원 기준)")
        else:
            lines.append("- 수치 비교 불가 (가격 표현 불명확)")

        return "\n".join(lines)

    except Exception as e:
        logger.error("budget_check_tool 실패: %s", e)
        return f"예산 확인 중 오류 발생: {e}"


def _to_int(price_str: str) -> int | None:
    """한국어 가격 표현을 정수(원)로 변환한다.

    지원 형식: "15,000원", "2만원", "1만5천원", "8천원"
    변환 실패 시 None을 반환한다.
    """
    s = price_str.replace(",", "").replace("원", "").replace(" ", "")
    try:
        if "만" in s:
            parts = s.split("만")
            man   = int(parts[0]) * 10_000
            cheon = int(parts[1].replace("천", "")) * 1_000 if "천" in parts[1] and parts[1].replace("천", "") else 0
            return man + cheon
        if "천" in s:
            return int(s.replace("천", "")) * 1_000
        return int(s)
    except (ValueError, IndexError):
        return None


# ── 거리 계산 도구 ────────────────────────────────────────────────────────────


@tool
def distance_tool(
    user_location: str,
    restaurant_name: str,
    latitude: float,
    longitude: float,
) -> str:
    """사용자 위치에서 식당까지의 직선 거리를 계산한다.

    es_search_tool로 찾은 식당의 좌표를 이용해 거리를 계산할 때 사용한다.
    도보 기준 참고용이며 실제 이동 거리와 다를 수 있다.

    Args:
        user_location  : 사용자 현재 위치명 (예: "홍대입구역", "강남구청").
        restaurant_name: 거리를 계산할 식당명.
        latitude       : 식당의 위도 (es_search_tool 결과에서 추출).
        longitude      : 식당의 경도 (es_search_tool 결과에서 추출).
    """
    try:
        coords = geocode(user_location)
        if not coords:
            return f"'{user_location}' 위치를 찾을 수 없습니다."

        user_lat, user_lng = coords
        dist_km = haversine(user_lat, user_lng, latitude, longitude)

        # 1km 미만은 m 단위로 표시
        dist_str = f"{dist_km * 1000:.0f}m" if dist_km < 1.0 else f"{dist_km:.1f}km"
        walk_min = int(dist_km * 1000 / 67)  # 도보 평균 67m/분 기준

        return (
            f"[거리 계산 결과]\n"
            f"- 출발: {user_location}\n"
            f"- 목적지: {restaurant_name}\n"
            f"- 직선 거리: {dist_str}\n"
            f"- 도보 예상 시간: 약 {walk_min}분"
        )

    except Exception as e:
        logger.error("distance_tool 실패: %s", e)
        return f"거리 계산 중 오류 발생: {e}"
