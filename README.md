# Research Earnings Agent

DART 공시 데이터로 **실적 코멘트를 작성하고, 모든 숫자와 원인 서술을 검증한 뒤에만 내보내는** 리서치 보조 AI Agent.

> 원칙: **숫자는 코드가 계산하고, AI는 쓰기만 한다. 그리고 쓴 것은 다시 검증한다.**

**데모**: https://research-earnings-agent.vercel.app — 저장된 평가 결과로 만든 정적 페이지, API 호출 없음

## 결과 (11개 기업 × 2개 분기 = 22건)

| 구분 | 숫자 수 | 오류 | 오류율 | 검증 통과 |
|---|---|---|---|---|
| 베이스라인 (DART 원천 행을 주고 LLM이 직접 계산, 검증 없음) | 285 | 11 | 3.9% | - |
| Agent (팩트 테이블 + 검색 + 검증 루프) | 251 | 0 | 0.0% | 22/22 |

- 베이스라인 오류 11건: 증감 방향 반대 3, 자릿수 오류 2, 계산 오류 2, 소수점 오차 3, 재작성 무시 1
- 자동 채점이 '오류'로 표시한 숫자는 모두 원천 데이터와 수기 대조했고, 그 과정에서 찾은 검증기 오탐 6종을 고친 뒤의 수치입니다 → [평가 수기 검토 기록](data/eval/REVIEW.md)
- 금액 표기(예: 104조 6,155억원)까지 코드가 만들도록 바꾸자 Agent 1차 초안 오류가 0.8% → 0%로 감소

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
| `kg.py` | 온톨로지(6개 클래스·8개 관계), LLM 추출, **근거 원문에 이름이 있는 것만 채택**, NetworkX 그래프, Neo4j Cypher 내보내기 |
| `verify.py` | LLM 없이 규칙으로 검증: 팩트에 없는 숫자, 증감 방향 오류, 없는 흑자전환, 근거 없는 원인 서술·최상급 표현, 없는 인용 번호 |
| `agent.py` | LangGraph 에이전트, 비교용 베이스라인 |
| `llm.py` | Gemini 호출, 재시도, 입력 해시 기반 응답 캐시 |
| `mcp_server.py` | 도구 6개를 MCP로 공개 (기업 목록·팩트·공시 검색·KG·검증·작성) |
| `app.py` | Streamlit 데모 |
| `web/` | 정적 데모 (`scripts/export_web.py`로 생성) |

## 실행

```bash
uv sync
# .env: GEMINI_API_KEY=..., DART_API_KEY=...   (EMBED_PROVIDER=gemini 로 Gemini 임베딩 사용 가능)
python scripts/build.py                       # 수집·팩트·색인·지식그래프
python scripts/eval.py --period 2026Q3 --period 2026Q2
python scripts/export_web.py                  # 정적 데모 데이터
streamlit run app.py
python -m ragent.mcp_server                   # MCP (stdio)
pytest
```

`data/llm_cache/`에 평가에 쓴 LLM 응답이 들어 있어, 같은 설정으로 평가를 다시 돌리면 API 호출 없이 같은 결과가 나옵니다.

## 데이터

공개 데이터(DART 전자공시)만 사용합니다. 투자의견·목표주가는 생성하지 않습니다.
