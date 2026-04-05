"""한국 맛집 파인더 도구 패키지.

## 모듈 구성

| 모듈 | 역할 |
|------|------|
| `agent_tools`  | LangChain `@tool` 래퍼 — 에이전트가 직접 호출하는 도구 |
| `es_search`    | Elasticsearch BM25 / Dense / RRF 하이브리드 검색 |
| `naver_search` | 네이버 블로그 검색 API 래퍼 |
| `naver_distance` | 위치명 좌표 변환 (KATEC→WGS84) 및 Haversine 거리 계산 |
"""
