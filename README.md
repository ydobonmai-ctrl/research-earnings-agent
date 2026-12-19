# Research Earnings Agent

DART 공시 데이터로 **실적 코멘트를 작성하고, 모든 숫자와 원인 서술을 검증한 뒤에만 내보내는** 리서치 보조 AI Agent.

> 원칙: **숫자는 코드가 계산하고, AI는 쓰기만 한다. 그리고 쓴 것은 다시 검증한다.**

**데모**: https://research-earnings-agent.vercel.app — 저장된 평가 결과 비교 + **직접 검증해 보기**(문장을 써 넣으면 AWS Lambda의 검증 API가 숫자표·공시 근거와 대조, LLM 호출 없음)

![같은 분기, 검증 없는 LLM과 Agent 비교](docs/web_cmp.png)

## 결과 (11개 기업 × 2개 분기 = 22건)

| 구분 | 숫자 수 | 오류 | 오류율 | 검증 통과 |
|---|---|---|---|---|
| 베이스라인 (DART 원천 행을 주고 LLM이 직접 계산, 검증 없음) | 285 | 11 | 3.9% | - |
| Agent (팩트 테이블 + 검색 + 검증 루프) | 251 | 0 | 0.0% | 22/22 |

- 베이스라인 오류 11건: 증감 방향 반대 3, 자릿수 오류 2, 계산 오류 2, 소수점 오차 3, 재작성 무시 1
- 자동 채점이 '오류'로 표시한 숫자는 모두 원천 데이터와 수기 대조했고, 그 과정에서 찾은 검증기 오탐 6종을 고친 뒤의 수치입니다 → [평가 수기 검토 기록](data/eval/REVIEW.md)
- 코멘트 단위로는 베이스라인 22건 중 6건(27%)에 틀린 숫자가 1개 이상, Agent는 0건
- 금액 표기(예: 104조 6,155억원)까지 코드가 만들도록 바꾸자 Agent 1차 초안 오류가 0.8% → 0%로 감소
- 검색: 정답이 정해진 질의 215개에서 상위 3개 적중률 하이브리드 90.0%·69.5%, 벡터 단독 83.6%·64.8%, BM25 단독 86.4%·51.4% (원문 단어 질의·바꿔 쓴 질의) → [검색 평가 기록](data/eval/RETRIEVAL.md)

## 구조

```
DART OpenAPI ─┬─ 주요계정 ──→ 팩트 테이블 (분기 단독·4Q 역산·재작성 기준 YoY/QoQ·이익률·누적, 정합성 점검)
              └─ 정기보고서 원문 ──→ '사업의 내용' 청크 ─┬─ BGE-M3 벡터(Chroma) + BM25 → RRF 하이브리드 검색 (RAG)
                                                          └─ 온톨로지 기반 LLM 추출 → 근거 대조 → 지식그래프

LangGraph:  load_facts → retrieve → draft → verify ─┬─ 통과 → 출력
                                         ↑           └─ 실패 → 오류 목록을 넣어 재작성 (최대 2회)
```

| 모듈 | 역할 |
|---|---|
| `dart.py` | DART API 클라이언트 (응답 캐시) |
| `financials.py` | 분기 단독 실적, 4분기 = 연간 − 3분기 누적, 재작성 기준 전년 비교, 증감률·이익률, 흑자/적자 전환, "분기 합계 = 누적" 점검 → 재작성 감지 시 전분기 비교 차단 |
| `corpus.py` | 공시 원문 XML → '사업의 내용' 섹션 → 청크 |
| `rag.py` | 로컬 임베딩(BGE-M3) 또는 Gemini 임베딩 + Chroma, 문자 바이그램 BM25, RRF 결합, 중복 문단 제거, 질의 임베딩 캐시 |
| `kg.py` | 온톨로지(6개 클래스·9개 관계), LLM 추출, **근거 원문에 이름이 있는 것만 채택**, 공급사 → 고객사 방향 고정, NetworkX 그래프, Neo4j Cypher 내보내기 |
| `guidance.py` | **경영진 발언 KG**: 실적 보도자료·컨퍼런스콜 속기록에서 앞으로에 대한 발언 추출(원문 인용 대조) → 다음 분기 실적과 판정(숫자는 코드, 나머지는 LLM 후보 + 사람 검토) |
| `verify.py` | LLM 없이 규칙으로 검증: 팩트에 없는 숫자, 증감 방향 오류, 없는 흑자전환, 근거 없는 원인 서술·최상급 표현, 없는 인용 번호 |
| `agent.py` | LangGraph 에이전트, 비교용 베이스라인 |
| `llm.py` | Gemini 호출, 재시도, 입력 해시 기반 응답 캐시 |
| `mcp_server.py` | 도구 6개를 MCP로 공개 (기업 목록·팩트·공시 검색·KG·검증·작성) |
| `app.py` | Streamlit 데모 |
| `web/` | 정적 데모 (`scripts/export_web.py`로 생성) |
| `lambda/` | 검증 API(AWS Lambda 함수 URL): `build.py`로 검증기 코드와 22건 팩트·근거를 묶어 배포, `deploy.sh`는 CLI 배포용 |

## 실행

```bash
uv sync
# .env: GEMINI_API_KEY=..., DART_API_KEY=...   (EMBED_PROVIDER=gemini 로 Gemini 임베딩 사용 가능)
python scripts/build.py                       # 수집·팩트·색인·지식그래프
python scripts/eval.py --period 2026Q3 --period 2026Q2
python scripts/export_web.py                  # 정적 데모 데이터
python scripts/fetch_guidance.py              # 보도자료·속기록 원문 수집 (data/raw, git 제외)
python scripts/build_guidance.py              # 경영진 발언 추출·판정 → data/guidance.json
python scripts/eval_retrieval.py              # 검색 품질: 벡터·BM25·하이브리드 비교 → data/eval/RETRIEVAL.md
python scripts/load_neo4j.py                  # KG + 실적 + 발언 → Neo4j (.env: NEO4J_URI/USERNAME/PASSWORD)
streamlit run app.py
python -m ragent.mcp_server                   # MCP (stdio)
pytest
```

`data/llm_cache/`에 평가에 쓴 LLM 응답이 들어 있어, 같은 설정으로 평가를 다시 돌리면 API 호출 없이 같은 결과가 나옵니다.

## 한계와 다음 단계

- **작성 시점**: 분기보고서(분기 말 약 45일 후) 기준이라 실적 발표 당일 코멘트에는 늦음 → DART 잠정실적 공시로 당일 초안, 분기보고서 공시 후 부문·원인 보강
- **비교 기준**: 컨센서스(유료 데이터)·하우스 추정치가 없어 "예상 대비 상회/하회" 판단 불가 → 추정치 입력 칸을 두고 같은 검증기로 대조
- **분석 깊이**: 전사 합계 위주이고 원인 서술은 22건 중 4건(근거 없는 원인은 막도록 설계한 결과) → 부문별 실적·IR 자료로 근거 확장
- **지식그래프**: 거래 관계 방향이 섞인 v1을 공급사/고객사/제휴로 나눠 v2로 재추출하고 Neo4j에 적재 (데모 화면은 Agent 평가에 쓴 v1 맥락을 그대로 표시)
- **경영진 발언**: 탐방·NDR 메모 대신 공개 보도자료·속기록으로 발언 116개를 구조화, 2분기 발언은 3분기 결과로 판정(맞음 8·틀림 2·판단불가 8). LLM 판정 8건 중 3건을 사람 검토로 바로잡음 → [GUIDANCE_REVIEW.md](data/eval/GUIDANCE_REVIEW.md). 4분기 목표 발언 88개는 4분기 실적 후 판정
- **검증 범위**: 인용 문장이 원문 의미와 맞는지는 규칙으로 판정하지 못함 → 사람 검토 단계 유지 · 평가 22건을 분기·모델별로 확대

## 데이터

공개 데이터(DART 전자공시)만 사용합니다. 투자의견·목표주가는 생성하지 않습니다.
