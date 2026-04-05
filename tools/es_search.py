"""Elasticsearch BM25 / Dense(KNN) / RRF 하이브리드 검색 모듈.

검색 흐름:
    1. BM25 스파스 검색: 키워드 매칭 기반 검색. 음식 종류가 감지되면 must 필터 추가.
    2. Dense KNN 검색: bge-m3 임베딩 기반 의미론적 검색.
    3. RRF 퓨전: 두 결과를 Reciprocal Rank Fusion으로 결합해 최종 순위 결정.

환경변수:
    ES_HOST                  : Elasticsearch 호스트 (기본값: http://localhost:9200)
    ES_INDEX                 : 인덱스 이름 (기본값: restaurant_docs)
    ES_API_KEY               : Elasticsearch API 키
    OPENROUTER_API_KEY       : 임베딩 API 키
    OPENROUTER_EMBEDDING_MODEL: 임베딩 모델 (기본값: baai/bge-m3)
"""

import logging
import os
from typing import Any, Optional, Tuple

import requests
from elasticsearch import Elasticsearch

logger = logging.getLogger(__name__)


# ── Elasticsearch 클라이언트 ──────────────────────────────────────────────────


def get_es_client() -> Elasticsearch:
    """환경변수로부터 Elasticsearch 클라이언트를 생성한다."""
    return Elasticsearch(
        hosts=[os.getenv("ES_HOST", "http://localhost:9200")],
        api_key=os.getenv("ES_API_KEY"),
    )


# ── 음식 종류 추출 ────────────────────────────────────────────────────────────

# 한글/영문 키워드 → Elasticsearch cuisines 필드 필터 값 매핑
_CUISINE_MAP: dict[str, str] = {
    # 한식
    "한식": "Korean",     "한국": "Korean",     "korean": "Korean",
    "삼겹살": "Korean",   "갈비": "Korean",     "불고기": "Korean",
    "비빔밥": "Korean",   "냉면": "Korean",     "국밥": "Korean",
    "순대": "Korean",     "치킨": "Korean",     "족발": "Korean",
    "보쌈": "Korean",     "해장국": "Korean",   "설렁탕": "Korean",
    "부대찌개": "Korean", "순두부": "Korean",   "곱창": "Korean",
    "떡볶이": "Korean",   "분식": "Korean",     "포차": "Korean",
    # 일식
    "일식": "Japanese",   "일본": "Japanese",   "japanese": "Japanese",
    "초밥": "Japanese",   "스시": "Japanese",   "라멘": "Japanese",
    "우동": "Japanese",   "텐동": "Japanese",   "돈카츠": "Japanese",
    "이자카야": "Japanese",
    # 중식
    "중식": "Chinese",    "중국": "Chinese",    "chinese": "Chinese",
    "짜장": "Chinese",    "짬뽕": "Chinese",    "마라": "Chinese",
    "딤섬": "Chinese",
    # 양식·서양
    "양식": "Western",    "서양": "Western",    "western": "Western",
    "이탈리안": "Italian","이탈리아": "Italian","italian": "Italian",
    "파스타": "Italian",  "피자": "Italian",
    "프랑스": "French",   "french": "French",
    "멕시칸": "Mexican",  "멕시코": "Mexican",  "mexican": "Mexican",
    "타코": "Mexican",
    # 아시안
    "태국": "Thai",       "thai": "Thai",       "팟타이": "Thai",
    "인도": "Indian",     "indian": "Indian",   "커리": "Indian",
    # 기타
    "유럽": "European",   "european": "European",
}


def extract_cuisine_type(query: str) -> Tuple[Optional[str], str]:
    """쿼리에서 음식 종류 키워드를 추출한다.

    Args:
        query: 검색 쿼리 문자열.

    Returns:
        (cuisine_keyword, query) 튜플.
        cuisine_keyword: cuisines 필드 필터 값 (예: "Korean"). 없으면 None.
    """
    query_lower = query.lower()
    for keyword, cuisine in _CUISINE_MAP.items():
        if keyword in query_lower:
            logger.info("음식 종류 감지: '%s' → '%s'", keyword, cuisine)
            return cuisine, query
    return None, query


# ── BM25 스파스 검색 ──────────────────────────────────────────────────────────


def search_bm25(query: str, size: int = 10) -> list[dict[str, Any]]:
    """Elasticsearch BM25 스파스 검색을 수행한다.

    음식 종류가 감지되면 cuisines 필드를 must 조건으로 추가해
    관련 없는 결과를 필터링한다.

    Args:
        query: 검색 쿼리.
        size : 반환 개수.

    Returns:
        [{"id": str, "score": float, "source": dict}, ...] 형식의 결과 목록.
    """
    index        = os.getenv("ES_INDEX", "restaurant_docs")
    cuisine_type, _ = extract_cuisine_type(query)

    if cuisine_type:
        # 음식 종류 must 필터 + 텍스트 should 조합
        es_query = {
            "bool": {
                "must": [{"match": {"cuisines": {"query": cuisine_type, "operator": "or"}}}],
                "should": [
                    {"match": {"cuisines": {"query": query, "boost": 3.0}}},
                    {"multi_match": {
                        "query":  query,
                        "fields": ["restaurant_name^2", "text_content^2", "city^2",
                                   "address", "locality", "locality_verbose"],
                        "type":   "best_fields",
                    }},
                ],
                "minimum_should_match": 1,
            }
        }
    else:
        # 음식 종류 없으면 전체 필드 텍스트 검색
        es_query = {
            "bool": {
                "should": [{"multi_match": {
                    "query":  query,
                    "fields": ["restaurant_name^2", "text_content^2", "city^2",
                               "address", "locality", "locality_verbose"],
                    "type":   "best_fields",
                }}],
                "minimum_should_match": 1,
            }
        }

    es   = get_es_client()
    res  = es.search(index=index, body={"query": es_query, "size": size})
    hits = res.get("hits", {}).get("hits", [])
    logger.info("BM25 검색 결과: %d개", len(hits))
    return [{"id": h["_id"], "score": h["_score"], "source": h["_source"]} for h in hits]


# ── Dense(KNN) 검색 ───────────────────────────────────────────────────────────


def get_embedding(text: str) -> list[float]:
    """OpenRouter bge-m3 모델로 텍스트 임베딩 벡터를 생성한다.

    Args:
        text: 임베딩할 텍스트.

    Returns:
        임베딩 벡터 (float 리스트, 1024차원).

    Raises:
        RuntimeError: API 호출 실패 또는 응답 형식 오류 시.
    """
    api_key = os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY 환경변수가 설정되지 않았습니다.")

    response = requests.post(
        "https://openrouter.ai/api/v1/embeddings",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": os.getenv("OPENROUTER_HTTP_REFERER", ""),
            "X-Title":      os.getenv("OPENROUTER_APP_NAME", "Korean Restaurant Finder"),
        },
        json={
            "model": os.getenv("OPENROUTER_EMBEDDING_MODEL", "baai/bge-m3"),
            "input": text,
        },
        timeout=30,
    )
    response.raise_for_status()

    try:
        return response.json()["data"][0]["embedding"]
    except (KeyError, IndexError) as e:
        raise RuntimeError(f"임베딩 응답 형식 오류: {response.json()}") from e


def search_dense(query: str, size: int = 10) -> list[dict[str, Any]]:
    """bge-m3 임베딩 기반 KNN 덴스 검색을 수행한다.

    Args:
        query: 검색 쿼리.
        size : 반환 개수.

    Returns:
        [{"id": str, "score": float, "source": dict}, ...] 형식의 결과 목록.
    """
    index        = os.getenv("ES_INDEX", "restaurant_docs")
    query_vector = get_embedding(query)

    es  = get_es_client()
    res = es.search(
        index=index,
        body={
            "knn": {
                "field":          "embedding",
                "query_vector":   query_vector,
                "k":              size,
                "num_candidates": size * 2,
            }
        },
    )
    hits = res.get("hits", {}).get("hits", [])
    logger.info("Dense 검색 결과: %d개", len(hits))
    return [{"id": h["_id"], "score": float(h["_score"]), "source": h["_source"]} for h in hits]


# ── RRF (Reciprocal Rank Fusion) ─────────────────────────────────────────────


def rrf_fusion(
    sparse: list[dict[str, Any]],
    dense:  list[dict[str, Any]],
    k: int = 60,
) -> list[dict[str, Any]]:
    """BM25와 Dense 결과를 RRF 알고리즘으로 결합한다.

    RRF 공식: score(d) = Σ 1 / (k + rank(d))
    두 목록에서 모두 상위권에 등장하는 문서일수록 높은 점수를 얻는다.

    Args:
        sparse: BM25 검색 결과.
        dense : Dense 검색 결과.
        k     : RRF 상수 (기본값 60).

    Returns:
        RRF 점수 내림차순으로 정렬된 결과 목록.
    """
    scores: dict[str, dict[str, Any]] = {}

    for result_list, rank_key in [(sparse, "sparse_rank"), (dense, "dense_rank")]:
        for rank, result in enumerate(result_list):
            doc_id    = result["id"]
            rrf_score = 1.0 / (k + rank + 1)

            if doc_id not in scores:
                scores[doc_id] = {
                    "id":          doc_id,
                    "source":      result["source"],
                    "rrf_score":   rrf_score,
                    "sparse_rank": None,
                    "dense_rank":  None,
                }
            else:
                scores[doc_id]["rrf_score"] += rrf_score

            scores[doc_id][rank_key] = rank + 1

    return sorted(scores.values(), key=lambda x: x["rrf_score"], reverse=True)
