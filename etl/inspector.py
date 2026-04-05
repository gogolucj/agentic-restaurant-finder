"""Elasticsearch에 적재된 음식점 데이터를 조회하는 스크립트.

## 실행 방법

```bash
# 전체 요약 (지역별·음식별 분포)
python -m etl.inspector

# 특정 지역 필터
python -m etl.inspector --locality 홍대

# 특정 음식 종류 필터
python -m etl.inspector --cuisine Korean

# 키워드 검색
python -m etl.inspector --query 삼겹살

# 출력 개수 지정
python -m etl.inspector --size 20
```
"""

import argparse
import os
from collections import Counter

from dotenv import load_dotenv
from elasticsearch import Elasticsearch

load_dotenv()

ES_HOST  = os.getenv("ES_HOST", "http://localhost:9200")
ES_INDEX = os.getenv("ES_INDEX", "restaurant_docs")


def connect() -> Elasticsearch:
    """Elasticsearch 클라이언트를 생성하고 연결을 확인한다."""
    es = Elasticsearch(hosts=[ES_HOST])
    if not es.ping():
        print(f"[오류] Elasticsearch 연결 실패: {ES_HOST}")
        raise SystemExit(1)
    return es


def print_summary(es: Elasticsearch) -> None:
    """전체 문서 수, 지역별·음식별 분포를 출력한다."""
    total = es.count(index=ES_INDEX)["count"]
    print(f"\n{'='*50}")
    print(f"  인덱스: {ES_INDEX}  |  총 문서 수: {total}개")
    print(f"{'='*50}\n")

    # locality는 keyword 필드라 term 집계 사용
    res = es.search(
        index=ES_INDEX,
        body={
            "size": 0,
            "aggs": {
                "by_locality": {"terms": {"field": "locality", "size": 30}},
            },
        },
    )

    print("[ 지역별 분포 ]")
    for bucket in res["aggregations"]["by_locality"]["buckets"]:
        print(f"  {bucket['key']:<12} {bucket['doc_count']}개")

    print("\n[ 음식 종류별 분포 ]")
    # cuisines는 text 필드라 term 집계 대신 전체 스캔으로 카운트
    cuisine_counter: Counter = Counter()
    scan_res = es.search(
        index=ES_INDEX,
        body={"size": 1000, "_source": ["cuisines"]},
        scroll="1m",
    )
    scroll_id = scan_res["_scroll_id"]
    hits = scan_res["hits"]["hits"]

    while hits:
        for hit in hits:
            raw = hit["_source"].get("cuisines", "")
            for c in raw.split(","):
                c = c.strip()
                if c:
                    cuisine_counter[c] += 1
        scroll_res = es.scroll(scroll_id=scroll_id, scroll="1m")
        scroll_id  = scroll_res["_scroll_id"]
        hits       = scroll_res["hits"]["hits"]

    es.clear_scroll(scroll_id=scroll_id)

    for cuisine, count in cuisine_counter.most_common(20):
        print(f"  {cuisine:<20} {count}개")


def print_docs(es: Elasticsearch, query: dict, size: int) -> None:
    """검색 조건에 맞는 문서 목록을 출력한다."""
    res = es.search(index=ES_INDEX, body={**query, "size": size})
    hits = res["hits"]["hits"]
    total = res["hits"]["total"]["value"]

    print(f"\n검색 결과: {total}개 중 {len(hits)}개 표시\n")
    print(f"{'#':<4} {'식당명':<22} {'지역':<10} {'음식 종류':<25} {'주소'}")
    print("-" * 90)

    for i, hit in enumerate(hits, start=1):
        s = hit["_source"]
        name     = s.get("restaurant_name", "")[:20]
        locality = s.get("locality", "")[:8]
        cuisines = s.get("cuisines", "")[:23]
        address  = s.get("address", "")[:35]
        print(f"{i:<4} {name:<22} {locality:<10} {cuisines:<25} {address}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Elasticsearch 음식점 데이터 조회")
    parser.add_argument("--locality", help="지역 필터 (예: 홍대)")
    parser.add_argument("--cuisine",  help="음식 종류 필터 (예: Korean)")
    parser.add_argument("--query",    help="키워드 검색 (예: 삼겹살)")
    parser.add_argument("--size",     type=int, default=10, help="출력 개수 (기본값: 10)")
    args = parser.parse_args()

    es = connect()

    # 필터 없으면 요약 출력
    if not any([args.locality, args.cuisine, args.query]):
        print_summary(es)
        return

    # 검색 조건 조립
    must = []
    if args.query:
        must.append({"multi_match": {"query": args.query, "fields": ["restaurant_name", "cuisines", "text_content"]}})
    if args.locality:
        must.append({"term": {"locality": args.locality}})
    if args.cuisine:
        must.append({"match": {"cuisines": args.cuisine}})

    body = {"query": {"bool": {"must": must}}}
    print_docs(es, body, args.size)


if __name__ == "__main__":
    main()
