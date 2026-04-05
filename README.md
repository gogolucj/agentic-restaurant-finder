# 🍽️ 한국 맛집 파인더
> **2025-2학기 빅데이터와 정보검색 과제**  
> LangGraph Agentic AI 아키텍처 기반 한국 음식점 추천 서비스.  
> Elasticsearch 하이브리드 검색, 네이버 블로그 리뷰, 예산 계산, 거리 계산을 조합해 맞춤형 맛집을 추천한다.

---

## 목차

1. [데모](#1-데모)
2. [시스템 개요](#2-시스템-개요)
   - 2.1 [기술 스택](#21-기술-스택)
   - 2.2 [오프라인 ETL](#22-오프라인-etl)
   - 2.3 [온라인 에이전트 런타임](#23-온라인-에이전트-런타임)
   - 2.4 [파일 구조](#24-파일-구조)
3. [시작하기](#3-시작하기)
   - 3.1 [전제 조건](#31-전제-조건)
   - 3.2 [설치](#32-설치)
   - 3.3 [환경변수 설정](#33-환경변수-설정)
   - 3.4 [데이터 준비 (ETL)](#34-데이터-준비-etl)
   - 3.5 [실행 방법](#35-실행-방법)
4. [에이전트](#4-에이전트)
   - 4.1 [파이프라인](#41-파이프라인)
   - 4.2 [노드](#42-노드)
   - 4.3 [상태 및 메모리](#43-상태-및-메모리)
   - 4.4 [도구](#44-도구)
5. [사용 시나리오](#5-사용-시나리오)

---

## 1. 데모

<img width="1451" height="707" alt="Image" src="https://github.com/user-attachments/assets/1b9d7220-06ad-454b-b923-98dd31eb9b60" />

---

## 2. 시스템 개요

### 2.1 기술 스택

| 항목 | 내용 |
|------|------|
| 언어 | Python 3.11 |
| 프레임워크 | LangGraph, FastAPI, Streamlit |
| LLM | OpenRouter gpt-4o-mini (전 노드 단일 모델) |
| 검색 DB | Elasticsearch 8.13 (BM25 + Dense KNN + RRF) |
| 리뷰·가격 | 네이버 블로그 검색 API (실시간) |
| 거리 계산 | 네이버 Local Search API 좌표 변환 (KATEC→WGS84) + Haversine 공식 |
| 데이터 수집 | 네이버 Local Search API (오프라인 ETL 배치 전용) |
| 임베딩 | baai/bge-m3 (OpenRouter, ETL 단계에서만 호출) |

---

### 2.2 오프라인 ETL

시스템은 **오프라인 ETL 파이프라인**과 **온라인 에이전트 런타임** 두 레이어로 분리된다.

```
Naver Local Search API
    │  지역 × 음식 종류 조합으로 음식점 수집
    ▼
etl/indexer.py
    │  임베딩 생성 (bge-m3) + ES 문서 변환
    ▼
Elasticsearch (restaurant_docs 인덱스)
    BM25 필드 + Dense 벡터 저장
```

**ES 문서 구조**

```json
{
  "restaurant_name": "홍대 연탄구이",
  "cuisines":        "Korean",
  "category_name":   "음식점>한식>고기요리",
  "city":            "서울",
  "locality":        "홍대",
  "address":         "서울 마포구 잔다리로 40",
  "phone":           "02-1234-5678",
  "place_url":       "https://map.naver.com/...",
  "latitude":        37.5563,
  "longitude":       126.9239,
  "text_content":    "홍대 연탄구이 Korean 음식점 한식 ...",
  "embedding":       [0.023, -0.041, ...]
}
```

---

### 2.3 온라인 에이전트 런타임

```
브라우저
    │  http://localhost:8501
    ▼
Streamlit UI (streamlit_app.py)
    │  HTTP / SSE 스트리밍
    ▼
FastAPI 서버 (server.py)  ← http://localhost:8000
    │
    ▼
LangGraph 파이프라인 (agent/)
    │
    ├── coordinator  → 전략 수립
    ├── planner      → 서브태스크 분해
    ├── search_agent → 도구 4종 자율 실행 (ReAct)
    ├── supervisor   → 답변 초안 작성
    ├── evaluator    → 품질 검토 및 재수정 결정
    └── final_output → 최종 포맷팅 + 세션 메모리 저장
```

---

### 2.4 파일 구조

```
agentic-korean-restaurant-finder/
│
├── agent/                      # LangGraph 파이프라인
│   ├── llm.py                  # OpenRouter LLM 클라이언트
│   ├── state.py                # AgentState 타입 정의
│   ├── graph.py                # 그래프 조립 및 컴파일
│   ├── nodes.py                # 에이전트 노드 구현 (6개)
│   ├── router.py               # 조건부 엣지 라우팅
│   └── memory.py               # 세션 단위 단기 메모리
│
├── tools/                      # 에이전트 도구
│   ├── agent_tools.py          # LangChain @tool 래퍼 (4종)
│   ├── es_search.py            # Elasticsearch BM25·Dense·RRF 검색
│   ├── naver_search.py         # 네이버 블로그 검색 API 래퍼
│   └── naver_distance.py       # 위치명 좌표 변환 (KATEC→WGS84) + Haversine 거리 계산
│
├── prompts/                    # 프롬프트 템플릿
│   ├── template.py             # .md 파일 로더 및 변수 치환
│   ├── coordinator.md
│   ├── planner.md
│   ├── search_agent.md
│   ├── supervisor.md
│   ├── evaluator.md
│   └── final_output.md
│
├── etl/                        # 오프라인 데이터 파이프라인 (배치 전용)
│   ├── naver_client.py         # Naver Local Search API 래퍼
│   ├── indexer.py              # 음식점 수집 + ES 인덱싱 스크립트
│   └── inspector.py            # ES 인덱스 데이터 조회 유틸
│
├── server.py                   # FastAPI 서버 (REST + SSE)
├── streamlit_app.py            # Streamlit 웹 UI
├── main.py                     # CLI 진입점
│
├── docker/Dockerfile           # Python 3.11 이미지
├── docker/docker-compose.yml   # ES + Kibana + API + UI 통합 실행
├── langgraph.json              # LangGraph CLI 설정
├── requirements.txt
└── .env.example                # 환경변수 템플릿
```

---

## 3. 시작하기

### 3.1 전제 조건

로컬 직접 실행 기준 요구사항이다. Docker Compose로 실행할 경우 Python 환경 없이 Docker만 있으면 된다.

| 항목 | 버전 |
|------|------|
| Python | 3.11 이상 |
| pip | 23.0 이상 권장 (`pip install --upgrade pip`) |
| Docker | 24.0 이상 (Docker Compose v2 포함) |

---

### 3.2 설치

```bash
git clone <repo-url>
cd multi-agent-restaurant-finder

python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

pip install -r requirements.txt
```

---

### 3.3 환경변수 설정

```bash
cp .env.example .env
```

`.env` 파일에 아래 값을 채운다.

```dotenv
# ── 필수 ──────────────────────────────────────────────────────
OPENROUTER_API_KEY=sk-or-...        # https://openrouter.ai 에서 발급

# 네이버 검색 API (블로그 리뷰·음식점 수집·거리 계산 모두 사용)
# https://developers.naver.com → 애플리케이션 등록 → 검색 API 선택
NAVER_CLIENT_ID=your_naver_client_id
NAVER_CLIENT_SECRET=your_naver_client_secret

# ── 선택 (기본값 사용 시 생략 가능) ───────────────────────────
LLM_MODEL=openai/gpt-4o-mini
OPENROUTER_EMBEDDING_MODEL=baai/bge-m3

ES_HOST=http://localhost:9200
ES_INDEX=restaurant_docs
```

> **모델 변경 팁**  
> `LLM_MODEL`은 Function Calling을 지원하는 모델이어야 한다.  
> gpt-4o-mini 외에 `anthropic/claude-3-haiku`, `google/gemini-flash-1.5` 등으로 교체 가능.

---

### 3.4 데이터 준비 (ETL)

에이전트가 검색하는 음식점 DB는 네이버 Local Search API로 수집해 Elasticsearch에 미리 적재해둔다.  
서비스 실행 전 **1회** 수행한다.

**1단계: Elasticsearch 실행**

```bash
cd docker
docker compose up -d elasticsearch
```

**2단계: 음식점 데이터 수집 및 인덱싱**

```bash
# 기본 실행 — 서울 15개 지역 × 15개 음식 종류
python -m etl.indexer

# 특정 지역·음식 종류만 수집
python -m etl.indexer --areas 홍대 강남 --foods 삼겹살 파스타

# 인덱스 초기화 후 재수집 (기존 인덱스 삭제 후 재생성, 모든 문서 삭제됨)
python -m etl.indexer --reset

# 수집 결과 확인
python -m etl.inspector
```

> **수집 규모 예시**  
> 15 지역 × 15 음식 × 최대 15건 = 최대 3,375건 → 중복 제거 후 약 500~1,500개

---

### 3.5 실행 방법

#### A. Docker Compose (권장)

> 첫 실행 시 [데이터 준비](#34-데이터-준비-etl)를 먼저 수행해야 한다.

```bash
cd docker
docker compose up -d
```

브라우저에서 http://localhost:8501 접속.

#### B. 로컬 직접 실행

터미널 2개를 열어 순서대로 실행한다.

```bash
# 터미널 1: FastAPI 서버
uvicorn server:app --reload --port 8000

# 터미널 2: Streamlit UI
streamlit run streamlit_app.py
```

#### C. CLI

```bash
# 단일 질문 (동기)
python main.py --query "홍대 삼겹살 맛집 추천해줘"

# 스트리밍 멀티 턴 채팅
python main.py --stream

# 기존 세션 이어서 대화
python main.py --stream --session <session_id>
```

#### D. LangGraph Studio (그래프 디버깅)

```bash
langgraph dev
```

---

## 4. 에이전트

### 4.1 파이프라인

```
coordinator
    │  사용자 질문 분석 + 고수준 계획 수립
    ▼
planner
    │  tool_mode 결정: restaurant / review / mixed
    ▼
search_agent  (ReAct: 4종 도구 자율 선택)
    │  es_search_tool · naver_review_tool
    │  budget_check_tool · distance_tool
    ▼
supervisor
    │  tool_trace 결과 종합 → 답변 초안 작성
    ▼
evaluator ──► 재수정 필요? ──► coordinator (최대 2회)
    │  품질 통과
    ▼
final_output
    │  최종 포맷팅 + 세션 메모리 갱신
    ▼
  END
```

---

### 4.2 노드

| 노드 | 레이어 | 역할 |
|------|--------|------|
| `coordinator`  | Super | 사용자 질문 분석 및 고수준 계획 수립 |
| `planner`      | Super | 서브태스크 분해, tool_mode 결정 |
| `search_agent` | Sub   | 4종 도구 자율 선택·실행 (ReAct) |
| `supervisor`   | Super | tool_trace 결과 종합 후 답변 초안 작성 |
| `evaluator`    | Super | 답변 품질 평가, 재수정 또는 통과 결정 |
| `final_output` | Super | 최종 포맷팅, 세션 메모리 갱신 |

---

### 4.3 상태 및 메모리

#### AgentState

모든 노드가 공유하는 단일 상태 객체.

| 필드 | 설명 |
|------|------|
| `user_query` | 사용자 입력 원문 |
| `core_plan` / `subtask` / `tool_mode` | 플래닝 결과 |
| `tool_trace` | search_agent 실행 누적 결과 |
| `draft_answer` / `final_answer` | 답변 초안·확정본 |
| `needs_revision` / `loop_count` | 재시도 루프 제어 (최대 2회, 초과 시 현재 draft_answer를 그대로 최종 답변으로 확정) |
| `session_memory` | 멀티 턴 맥락 요약 |

#### 메모리 구조

두 가지 메모리가 역할을 분담한다.

- **MemorySaver** (LangGraph 내장): `thread_id` 기준으로 AgentState 전체를 자동 영속화. 같은 `thread_id`로 호출하면 이전 상태가 복원된다.
- **session_memory** (커스텀): 매 턴 종료 시 `final_output` 노드가 핵심 정보만 추출해 저장. 다음 턴의 `coordinator`·`evaluator`가 "거기서", "첫 번째 식당" 같은 지시어를 해석하는 데 활용.

| 항목 | 내용 |
|------|------|
| `last_reco` | 직전 추천 식당 목록 |
| `last_final_answer` | 직전 최종 답변 (최대 2,000자) |
| `recent_turns` | 최근 5개 턴 기록 |

---

### 4.4 도구

search_agent가 자율적으로 선택·조합하는 4종 도구.

#### `es_search_tool`

Elasticsearch BM25 + Dense KNN + RRF 하이브리드 검색으로 음식점 목록을 반환한다.

> **임베딩 모델 호출 시점:** `baai/bge-m3`(OpenRouter)는 **오프라인 ETL 배치 시(`etl/indexer.py`)에만** 호출된다.  
> 온라인 에이전트 런타임의 Dense KNN 검색은 ES에 미리 저장된 벡터를 활용하므로 추가 OpenRouter API 호출이 발생하지 않는다.

```
검색 흐름:
쿼리
  ├── 음식 종류 감지 (Korean, Japanese, ...)
  ├── BM25 스파스 검색
  ├── bge-m3 Dense KNN 검색 (ETL 단계에서 미리 생성된 벡터 활용)
  └── RRF 결합 (score = Σ 1/(60 + rank))
```

#### `naver_review_tool`

네이버 블로그에서 특정 식당의 리뷰 포스팅을 검색한다.  
리뷰 텍스트에서 가격 표현(`15,000원`, `2만원` 등)을 자동 추출해 함께 반환한다.

#### `budget_check_tool`

가격에 특화된 블로그 검색(`{식당명} 메뉴 가격`)으로 언급된 가격들의 평균을 계산하고 1인 예산과 비교해 적합 여부를 판정한다.

```
판정 예시:
- 1인 예산: 20,000원
- 블로그 언급 가격: 15,000원, 18,000원
- 평균 추정 가격: 16,500원
- 판정: ✅ 예산 적합
```

#### `distance_tool`

사용자 위치명을 네이버 Local Search API로 좌표 변환 (KATEC→WGS84) 한 뒤  
es_search_tool이 반환한 식당 좌표와의 Haversine 직선 거리를 계산한다.

```
결과 예시:
- 출발: 홍대입구역
- 목적지: 홍대 연탄구이
- 직선 거리: 350m
- 도보 예상 시간: 약 5분
```

---

## 5. 사용 시나리오

멀티 턴 대화를 통해 맛집을 찾는 사용 흐름 예시.    
`session_id`를 유지하면 이전 대화 맥락이 이어진다.

**시나리오 1 — 지역·음식 기반 추천**

```bash
# 1턴: 기본 추천 요청
curl -X POST http://localhost:8000/query \
  -H "Content-Type: application/json" \
  -d '{"user_query": "홍대 삼겹살 맛집 추천해줘", "session_id": "my-session"}'

# 2턴: 이전 추천 결과 중 특정 식당 가격 문의 ("거기서"가 이전 추천을 가리킴)
curl -X POST http://localhost:8000/query \
  -H "Content-Type: application/json" \
  -d '{"user_query": "거기서 첫 번째 식당 얼마야?", "session_id": "my-session"}'
```

**시나리오 2 — 예산·거리 조건 추가**

```bash
# 1턴: 예산과 위치 조건을 포함한 추천 요청
curl -X POST http://localhost:8000/query \
  -H "Content-Type: application/json" \
  -d '{"user_query": "강남역에서 도보 10분 이내, 1인 2만원 이하 점심 한식 추천해줘", "session_id": "my-session-2"}'

# 2턴: 추천 식당 리뷰 확인
curl -X POST http://localhost:8000/query \
  -H "Content-Type: application/json" \
  -d '{"user_query": "두 번째 식당 블로그 리뷰 어때?", "session_id": "my-session-2"}'
```

**시나리오 3 — CLI 멀티 턴 채팅**

```bash
python main.py --stream

# 대화 예시
> 홍대 파스타 맛집 알려줘
> 첫 번째 식당 주소가 어떻게 돼?
> 거기 근처 다른 이탈리안 식당도 있어?
```
