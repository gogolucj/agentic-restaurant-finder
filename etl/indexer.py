"""Kakao Local API로 음식점 데이터를 수집해 Elasticsearch에 인덱싱하는 스크립트.

## 동작 흐름

```
Kakao Local API (키워드 검색)
    │  지역 × 음식 종류 조합으로 수집
    ▼
임베딩 생성 (OpenRouter bge-m3)
    │  각 문서에 Dense 검색용 벡터 추가
    ▼
Elasticsearch 인덱싱
    │  BM25 + Dense KNN 하이브리드 검색 가능 상태
    ▼
restaurant_docs 인덱스 완성
```

## 실행 방법

```bash
# 기본 실행 (내장 지역·음식 종류 조합으로 수집)
python -m etl.indexer

# 특정 지역만 수집
python -m etl.indexer --areas 홍대 강남 이태원

# 기존 인덱스 초기화 후 새로 적재
python -m etl.indexer --reset
```

## 환경변수

- `KAKAO_REST_API_KEY`: Kakao Developers REST API 키
- `OPENROUTER_API_KEY`: 임베딩 생성용
- `ES_HOST`: Elasticsearch 호스트 (기본값: http://localhost:9200)
- `ES_INDEX`: 인덱스 이름 (기본값: restaurant_docs)
"""

import argparse
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from elasticsearch import Elasticsearch, helpers

# 스크립트 디렉토리 기준으로 프로젝트 루트를 경로에 추가
sys.path.insert(0, str(Path(__file__).parent.parent))

load_dotenv()

from etl.naver_client import search_by_keyword  # noqa: E402

# ── 설정 ──────────────────────────────────────────────────────────────────

ES_HOST   = os.getenv("ES_HOST", "http://localhost:9200")
ES_INDEX  = os.getenv("ES_INDEX", "restaurant_docs")
EMB_DIM   = 1024  # bge-m3 출력 차원

# 수집 대상: 지역 × 음식 종류 조합
# 각 조합마다 Kakao API를 최대 3페이지(45개)까지 호출한다.
DEFAULT_AREAS = [
    "홍대", "강남", "이태원", "을지로", "합정",
    "신사", "종로", "마포", "여의도", "건대",
    "신촌", "성수", "압구정", "노량진", "대학로",
]

DEFAULT_FOOD_TYPES = [
    "삼겹살", "한정식", "초밥", "라멘", "파스타",
    "치킨", "해장국", "냉면", "마라탕", "스테이크",
    "부대찌개", "곱창", "회", "떡볶이", "갈비",
]

# Elasticsearch 인덱스 매핑
INDEX_MAPPING = {
    "mappings": {
        "properties": {
            "restaurant_name":  {"type": "text", "analyzer": "standard"},
            "cuisines":         {"type": "text", "analyzer": "standard"},
            "category_name":    {"type": "text", "analyzer": "standard"},
            "city":             {"type": "keyword"},
            "locality":         {"type": "keyword"},
            "locality_verbose": {"type": "text", "analyzer": "standard"},
            "address":          {"type": "text", "analyzer": "standard"},
            "phone":            {"type": "keyword"},
            "place_url":        {"type": "keyword", "index": False},
            "text_content":     {"type": "text", "analyzer": "standard"},
            "latitude":         {"type": "float"},
            "longitude":        {"type": "float"},
            "embedding": {
                "type": "dense_vector",
                "dims": EMB_DIM,
                "index": True,
                "similarity": "cosine",
            },
        }
    }
}


# ── 임베딩 생성 ───────────────────────────────────────────────────────────

import requests as _requests  # noqa: E402 (조건부 임포트 방지)

_EMBED_BATCH = 32  # 한 번의 API 호출로 처리할 최대 텍스트 수


def get_embeddings_batch(texts: list[str]) -> list[list[float] | None]:
    """여러 텍스트를 한 번의 API 호출로 임베딩한다.

    Args:
        texts: 임베딩할 텍스트 목록.

    Returns:
        각 텍스트에 대한 임베딩 벡터 목록. 실패 항목은 None.
    """
    api_key = os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        return [None] * len(texts)

    try:
        res = _requests.post(
            "https://openrouter.ai/api/v1/embeddings",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": os.getenv("OPENROUTER_EMBEDDING_MODEL", "baai/bge-m3"),
                "input": texts,
            },
            timeout=60,
        )
        res.raise_for_status()
        data = sorted(res.json()["data"], key=lambda x: x["index"])
        return [d["embedding"] for d in data]
    except Exception as e:
        print(f"    [경고] 배치 임베딩 실패: {e}")
        return [None] * len(texts)


# ── Elasticsearch ─────────────────────────────────────────────────────────


def create_index(es: Elasticsearch, index: str) -> None:
    """인덱스가 없으면 생성한다."""
    if es.indices.exists(index=index):
        print(f"[인덱스] '{index}' 이미 존재")
        return
    es.indices.create(index=index, body=INDEX_MAPPING)
    print(f"[인덱스] '{index}' 생성 완료")


def reset_index(es: Elasticsearch, index: str) -> None:
    """인덱스를 삭제하고 새로 생성한다."""
    if es.indices.exists(index=index):
        es.indices.delete(index=index)
        print(f"[초기화] 기존 인덱스 '{index}' 삭제")
    create_index(es, index)


# ── 데이터 수집 ───────────────────────────────────────────────────────────


def collect_places(areas: list[str], food_types: list[str]) -> dict[str, dict]:
    """지역 × 음식 종류 조합으로 Kakao API를 호출해 음식점을 수집한다.

    중복 제거를 위해 Kakao place ID를 키로 사용한다.

    Args:
        areas     : 검색할 지역 목록.
        food_types: 검색할 음식 종류 목록.

    Returns:
        `{kakao_id: place_dict}` 형식의 중복 제거된 음식점 딕셔너리.
    """
    collected: dict[str, dict] = {}

    total_queries = len(areas) * len(food_types)
    done = 0

    for area in areas:
        for food in food_types:
            query = f"{area} {food}"
            done += 1
            print(f"  [{done:>3}/{total_queries}] 검색 중: '{query}'", end="", flush=True)

            new_count = 0
            try:
                result = search_by_keyword(query=query, display=5, start=1)
                for place in result["places"]:
                    pid = place["id"]
                    if pid and pid not in collected:
                        place["locality"] = area
                        place["city"] = "서울"
                        collected[pid] = place
                        new_count += 1

            except Exception as e:
                print(f" → [오류] {e}")
                time.sleep(1.0)  # 403 등 오류 발생 시 대기 후 재개
                continue

            print(f" → +{new_count}개 (누적 {len(collected)}개)")
            time.sleep(0.5)

    return collected


# ── 문서 변환 ─────────────────────────────────────────────────────────────


def build_document(place: dict) -> dict:
    """Kakao place 딕셔너리를 ES 문서로 변환한다 (임베딩 제외).

    Args:
        place: `search_by_keyword` 반환 place 딕셔너리.

    Returns:
        ES 인덱싱용 문서 딕셔너리 (embedding 필드 없음).
    """
    text_content = " ".join(filter(None, [
        place.get("place_name"),
        place.get("category_name"),
        place.get("cuisines"),
        place.get("city"),
        place.get("locality"),
        place.get("address"),
        place.get("road_address"),
    ]))

    return {
        "restaurant_name":  place.get("place_name", ""),
        "cuisines":         place.get("cuisines", "Korean"),
        "category_name":    place.get("category_name", ""),
        "city":             place.get("city", "서울"),
        "locality":         place.get("locality", ""),
        "locality_verbose": place.get("locality", ""),
        "address":          place.get("road_address") or place.get("address", ""),
        "phone":            place.get("phone", ""),
        "place_url":        place.get("place_url", ""),
        "latitude":         place.get("latitude"),
        "longitude":        place.get("longitude"),
        "text_content":     text_content,
    }


# ── 인덱싱 ────────────────────────────────────────────────────────────────


def index_documents(es: Elasticsearch, index: str, places: dict[str, dict]) -> None:
    """수집된 음식점 데이터를 Elasticsearch에 bulk 인덱싱한다.

    임베딩은 _EMBED_BATCH 단위로 묶어 한 번의 API 호출로 처리한다.

    Args:
        es    : Elasticsearch 클라이언트.
        index : 인덱스 이름.
        places: `collect_places` 반환값.
    """
    total = len(places)
    print(f"\n[인덱싱] 총 {total}개 문서\n")

    # 1단계: 문서 빌드 (임베딩 없이)
    ids  = list(places.keys())
    docs = [build_document(places[pid]) for pid in ids]

    # 2단계: 배치 임베딩 생성
    texts = [doc["text_content"] for doc in docs]
    print(f"[임베딩] {total}개를 {_EMBED_BATCH}개씩 배치 처리 중...")
    for batch_start in range(0, total, _EMBED_BATCH):
        batch_texts   = texts[batch_start: batch_start + _EMBED_BATCH]
        batch_vectors = get_embeddings_batch(batch_texts)
        for offset, vector in enumerate(batch_vectors):
            if vector:
                docs[batch_start + offset]["embedding"] = vector
        end = min(batch_start + _EMBED_BATCH, total)
        print(f"  {end}/{total} 완료")

    # 3단계: bulk 인덱싱
    actions = [
        {"_index": index, "_id": pid, "_source": doc}
        for pid, doc in zip(ids, docs)
    ]
    for i, (doc, pid) in enumerate(zip(docs, ids), start=1):
        emb_flag = "✓" if doc.get("embedding") else "-"
        print(f"  [{i:>4}/{total}] [{emb_flag}] {doc['restaurant_name']:<25} {doc['locality']}")

    success, failed = helpers.bulk(es, actions, raise_on_error=False)
    print(f"\n[완료] 성공: {success}개 / 실패: {len(failed)}개")
    if failed:
        for err in failed:
            print(f"  [오류] {err}")


# ── CLI ───────────────────────────────────────────────────────────────────


def main() -> None:
    """데이터 수집 및 인덱싱 메인 함수."""
    parser = argparse.ArgumentParser(
        description="Kakao Local API로 맛집 데이터를 수집해 Elasticsearch에 인덱싱한다."
    )
    parser.add_argument(
        "--areas", nargs="+", default=DEFAULT_AREAS,
        help="검색할 지역 목록 (기본값: 서울 주요 15개 지역)",
    )
    parser.add_argument(
        "--foods", nargs="+", default=DEFAULT_FOOD_TYPES,
        help="검색할 음식 종류 목록",
    )
    parser.add_argument(
        "--index", default=ES_INDEX,
        help=f"Elasticsearch 인덱스 이름 (기본값: {ES_INDEX})",
    )
    parser.add_argument(
        "--reset", action="store_true",
        help="기존 인덱스를 삭제하고 새로 생성",
    )
    args = parser.parse_args()

    # Elasticsearch 연결 확인
    es = Elasticsearch(hosts=[ES_HOST])
    if not es.ping():
        print(f"[오류] Elasticsearch 연결 실패: {ES_HOST}")
        sys.exit(1)
    print(f"[연결] Elasticsearch: {ES_HOST}")

    # 인덱스 준비
    if args.reset:
        reset_index(es, args.index)
    else:
        create_index(es, args.index)

    # 데이터 수집
    print(f"\n[수집 시작] 지역 {len(args.areas)}개 × 음식 {len(args.foods)}개 조합\n")
    places = collect_places(args.areas, args.foods)
    print(f"\n[수집 완료] 중복 제거 후 총 {len(places)}개 음식점\n")

    if not places:
        print("[오류] 수집된 데이터가 없습니다. KAKAO_REST_API_KEY를 확인하세요.")
        sys.exit(1)

    # 인덱싱
    index_documents(es, args.index, places)


if __name__ == "__main__":
    main()
