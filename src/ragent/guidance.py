"""경영진 발언(가이던스) 추출 → 다음 분기 실적과 대조.

탐방·NDR 메모의 공개 대체 자료로, 회사가 직접 공개한 실적 보도자료와 컨퍼런스콜 속기록을 쓴다.
- extract(): 앞으로에 대한 발언만 구조화 (대상·지표·방향·목표 시점·원문 인용). 인용은 원문에 그대로 있어야 채택.
- check(): 목표 시점이 지난 발언을 판정.
    회사 전체 매출·영업이익·이익률 → 숫자표(코드)로 판정
    사업부·제품 등 → 다음 분기 자료에서 근거 문장을 찾아 LLM이 판정, 근거 인용도 원문 대조
    목표 시점이 아직 오지 않은 발언 → "검증 대기"
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import llm

RAW = Path("data/raw/guidance")
SOURCES = Path("data/guidance_sources.json")
OUT = Path("data/guidance.json")
REVIEW = Path("data/guidance_review.json")

METRICS = ["매출", "영업이익", "영업이익률", "순이익", "출하량·판매량", "수요", "가격", "생산능력·가동률", "투자", "수주·계약", "점유율", "기타"]
DIRECTIONS = ["증가", "감소", "개선", "악화", "유지", "흑자전환", "달성", "확대", "축소", "기타"]

SCHEMA = {
    "type": "object",
    "properties": {"statements": {"type": "array", "items": {"type": "object", "properties": {
        "speaker": {"type": "string"},
        "subject": {"type": "string"},
        "subject_kind": {"type": "string", "enum": ["Company", "Segment", "Product", "Market"]},
        "metric": {"type": "string", "enum": METRICS},
        "direction": {"type": "string", "enum": DIRECTIONS},
        "target_period": {"type": "string"},
        "magnitude": {"type": "string"},
        "companies": {"type": "array", "items": {"type": "string"}},
        "measurable": {"type": "boolean"},
        "quote": {"type": "string"},
    }, "required": ["speaker", "subject", "subject_kind", "metric", "direction", "target_period", "magnitude", "companies", "measurable", "quote"]}}},
    "required": ["statements"],
}

PROMPT = """너는 증권사 리서치센터에서 탐방·NDR 메모를 구조화하는 데이터 엔지니어다.
아래는 {company}가 {period} 실적과 함께 공개한 {kind}이다 (공개일 {date}).

이 자료에서 '회사 또는 경영진이 앞으로에 대해 말한 발언'만 추출하라.
- 포함: 전망, 예상, 계획, 목표, 가이던스 (예: "하반기 출하량이 50% 이상 늘 것", "4분기 흑자 목표")
- 제외: 이미 나온 실적·집행 결과 설명(예: "2분기 Capex를 1조 원 집행했다"), 애널리스트의 질문, 일반적인 시장 해설, 주주환원·배당 일정
- speaker: 속기록이면 발언자 직책(예: CFO), 보도자료면 "회사"
- subject: 발언 대상. 회사 전체면 회사명, 아니면 사업부·제품·지역 이름 그대로
- target_period: 발언이 가리키는 시점을 아래 형식 하나로. 2026Q3, 2026Q4, 2026H2, 2026, 2027, 2028, 중장기
  ("3분기"는 2026Q3, "하반기"는 2026H2, "내년"은 2027, "올해"는 2026)
- magnitude: 수치나 정도가 있으면 원문 표현 그대로(예: "50% 이상", "두 자릿수"), 없으면 빈 문자열
- companies: 발언에 나오는 다른 회사 이름(고객사·공급사 등), 없으면 빈 배열
- measurable: 나중에 실적으로 맞았는지 확인할 수 있는 결과(지표의 증감, 흑자전환, 목표 수치, 가동 시점 등)를 말하면 true.
  "경쟁력을 강화할 방침", "~에 집중할 계획"처럼 노력·전략만 말하면 false
- quote: 근거가 되는 원문 문장을 한 글자도 바꾸지 말고 그대로 복사 (200자 이내)
- 한 문장에 대상이나 시점이 여러 개면 나눠서 추출

[자료]
{text}
"""

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": ["맞음", "틀림", "판단불가"]},
                   "evidence": {"type": "string"}, "reason": {"type": "string"}},
    "required": ["verdict", "evidence", "reason"],
}

JUDGE = """{company} 경영진이 {said_period} 실적 발표 때 한 발언이 {check_period} 실적 발표 자료로 맞았는지 판정하라.

[발언] {quote}
(대상: {subject} / 지표: {metric} / 방향: {direction} {magnitude})

[{check_period} 자료]
{text}

- 자료에 {check_period}에 실제로 일어난 결과를 적은 문장이 있고, 그 문장이 발언과 같은 대상·같은 지표를 다룰 때만 '맞음' 또는 '틀림'으로 판정한다.
- 근거로 쓸 수 없는 문장: 다음 분기 이후의 전망·계획·예정 문장, 대상이나 지표가 다른 문장(예: 점유율 발언인데 매출 문장).
- 그런 문장밖에 없으면 '판단불가'.
- evidence: 판정 근거 문장을 자료에서 한 글자도 바꾸지 말고 그대로 복사 (판단불가면 빈 문자열)
- reason: 한 문장으로
"""

NEXT_Q = {"2026Q2": "2026Q3", "2026Q3": "2026Q4"}
REPORTED = {"2026Q2", "2026Q3"}  # 실적이 이미 나온 분기
NUMERIC = {"매출": "revenue", "영업이익": "op_income", "순이익": "net_income"}


def _norm(s: str) -> str:
    return re.sub(r"[\s·・\-–—'\"‘’“”.,()]", "", s)


def _in_text(quote: str, text: str) -> bool:
    q = _norm(quote)
    return len(q) >= 8 and q in _norm(text)


def _doc(company: str, period: str) -> str | None:
    f = RAW / f"{company}_{period}.txt"
    return f.read_text(encoding="utf-8") if f.exists() else None


def extract(company: str, period: str, meta: dict) -> tuple[list[dict], int]:
    text = _doc(company, period)
    if not text:
        return [], 0
    out = llm.generate_json(
        PROMPT.format(company=company, period=period, kind=meta["type"], date=meta.get("date", ""), text=text[:40000]),
        schema=SCHEMA, temperature=0.0)
    kept, dropped = [], 0
    for s in out["statements"]:
        if not _in_text(s["quote"], text):
            dropped += 1  # 원문에 없는 인용은 버린다
            continue
        s.update(company=company, said_period=period, source_type=meta["type"], url=meta["url"])
        kept.append(s)
    return kept, dropped


FORWARD = re.compile(r"(계획|예정|전망|예상|방침|목표|기대|것으로 보|할 것|나갈 것|추진한다|강화한다)")


def _due(target: str, said: str) -> str | None:
    """판정 가능한 다음 분기. 목표 시점이 다음 분기 이전에 끝나면 그 분기를 돌려준다."""
    nq = NEXT_Q.get(said)
    if nq not in REPORTED:
        return None  # 다음 분기 실적이 아직 나오지 않았다
    if target == nq:
        return nq
    if said == "2026Q2" and target == "2026H2":
        return "2026Q3"  # 하반기 중 3분기까지만 확인 가능 (부분 확인)
    return None


def _numeric(s: dict, fact: dict) -> dict | None:
    """회사 전체 매출·영업이익·이익률 발언을 숫자표로 판정."""
    if s["subject_kind"] != "Company" or s["direction"] not in ("증가", "감소", "개선", "악화", "흑자전환", "유지"):
        return None
    m = fact["metrics"]
    if s["metric"] == "영업이익률":
        pp = fact.get("op_margin_qoq_pp")
        if pp is None:
            return None
        actual, label = pp, f"영업이익률 전분기 대비 {pp:+.1f}%p"
    elif s["metric"] in NUMERIC and NUMERIC[s["metric"]] in m:
        x = m[NUMERIC[s["metric"]]]
        if s["direction"] == "흑자전환":
            ok = (x.get("qoq_turn") == "흑자전환") or (x["value_eok"] > 0 and (x.get("prev_q_eok") or 0) <= 0)
            return {"verdict": "맞음" if ok else "틀림", "by": "숫자표",
                    "evidence": f"{x['label']} {x['value_eok']:,}억원 (전분기 {x.get('prev_q_eok'):,}억원)"}
        if x.get("qoq_pct") is None:
            return None
        actual, label = x["qoq_pct"], f"{x['label']} 전분기 대비 {x['qoq_pct']:+.1f}%"
    else:
        return None
    up = s["direction"] in ("증가", "개선")
    down = s["direction"] in ("감소", "악화")
    if up:
        ok = actual > 0
    elif down:
        ok = actual < 0
    else:  # 유지
        ok = abs(actual) < 3
    return {"verdict": "맞음" if ok else "틀림", "by": "숫자표", "evidence": label}


def check(s: dict, facts: dict[str, dict]) -> dict:
    if not s.get("measurable", True):
        return {"verdict": "검증 대상 아님", "by": None, "evidence": "", "reason": "결과가 아닌 노력·전략 발언"}
    due = _due(s["target_period"], s["said_period"])
    if not due:
        return {"verdict": "검증 대기", "by": None, "evidence": ""}
    partial = s["target_period"] == "2026H2"
    fact = facts.get(f"{s['company']}|{due}")
    r = _numeric(s, fact) if fact else None
    if r is None:
        text = _doc(s["company"], due)
        if not text:
            return {"verdict": "판단불가", "by": None, "evidence": "", "reason": f"{due} 자료 없음", "check_period": due}
        j = llm.generate_json(JUDGE.format(company=s["company"], said_period=s["said_period"], check_period=due,
                                           quote=s["quote"], subject=s["subject"], metric=s["metric"],
                                           direction=s["direction"], magnitude=s["magnitude"], text=text[:40000]),
                              schema=JUDGE_SCHEMA, temperature=0.0)
        if j["verdict"] != "판단불가" and not _in_text(j["evidence"], text):
            j = {"verdict": "판단불가", "evidence": "", "reason": "근거 인용이 원문에 없어 판정 보류"}
        elif j["verdict"] != "판단불가" and FORWARD.search(j["evidence"]):
            j = {"verdict": "판단불가", "evidence": j["evidence"], "reason": "근거가 결과가 아니라 전망·계획 문장이라 판정 보류(코드 규칙)"}
        r = {"verdict": j["verdict"], "by": "자료 대조", "evidence": j["evidence"], "reason": j.get("reason", "")}
    r["check_period"] = due
    if partial:
        r["partial"] = "하반기 발언을 3분기 실적으로만 확인"
    return r


def run(facts: dict[str, dict]) -> dict:
    src = json.loads(SOURCES.read_text(encoding="utf-8"))
    rows, log = [], {}
    for key, meta in src.items():
        company, period = key.split("|")
        st, dropped = extract(company, period, meta)
        log[key] = {"kept": len(st), "dropped_quote_mismatch": dropped}
        rows += st
    review = json.loads(REVIEW.read_text(encoding="utf-8")) if REVIEW.exists() else {}
    for i, s in enumerate(rows):
        s["id"] = f"G{i + 1:03d}"
        s["check"] = check(s, facts)
        r = next((v for k, v in review.items() if not k.startswith("_") and
                  k == f"{s['company']}|{s['said_period']}|{s['quote'][:len(k.split('|', 2)[2])]}"), None)
        s["final"] = s["check"]["verdict"]
        if r:
            s["review"] = r
            s["final"] = r["verdict"]
    out = {"statements": rows, "extract_log": log}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out
