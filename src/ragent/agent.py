"""실적 코멘트 에이전트 (LangGraph).

load_facts → retrieve → draft → verify ─┬─ 통과 → finalize
                          ↑             └─ 실패(최대 2회) → revise(=draft, 오류 피드백 포함)
"""
from __future__ import annotations

import json
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from . import kg as kgm
from . import llm
from .config import FACTS_PATH
from .financials import LABEL
from .verify import verify

MAX_REVISIONS = 2

SYSTEM = """너는 증권사 리서치센터의 실적 코멘트 작성 보조 AI다.
규칙:
1. 숫자는 [팩트 테이블]에 있는 값만 쓴다. 직접 계산하거나 추정한 숫자를 쓰지 않는다.
2. 금액은 표에 적힌 표기(예: 195조 2,532억원, 7,560억원)를 그대로 쓴다.
3. 증감률(%)·이익률 변화(%p)는 표의 값과 방향(증가/감소)을 그대로 쓴다. 표에 증감률이 비어 있으면(적자 기준 등) 증감률을 쓰지 말고 흑자전환/적자지속 등 상태 표현을 쓴다.
4. 실적 변화의 원인·배경은 [근거 문서]에 있는 내용만 쓰고, 그 문장 끝에 [S번호]를 붙인다. 근거가 없으면 원인을 쓰지 않는다. 근거 문서의 숫자를 쓸 때는 원문 표기 그대로 쓴다.
5. '사상 최대', '역대', '신기록' 같은 최상급 표현은 [근거 문서]에 그 내용이 있을 때만 [S번호]와 함께 쓴다. 제목에도 쓰지 않는다.
6. 투자의견·목표주가·주가 전망은 쓰지 않는다.
형식: 첫 줄은 한 줄 제목, 이어서 '- '로 시작하는 4~6개 문장."""


class State(TypedDict, total=False):
    company: str
    period: str
    fact: dict
    peer_facts: list[dict]
    kg_ctx: dict
    sources: list[dict]
    draft: str
    report: dict
    attempts: int
    history: list[dict]


_facts_cache: dict | None = None
_retriever = None


def facts_db() -> dict:
    global _facts_cache
    if _facts_cache is None:
        _facts_cache = json.loads(FACTS_PATH.read_text(encoding="utf-8"))
    return _facts_cache


def retriever():
    global _retriever
    if _retriever is None:
        from .rag import Retriever
        _retriever = Retriever()
    return _retriever


def won(x: int | None) -> str:
    """억원 정수를 리서치 표기로: 1952532 → '195조 2,532억원', 7560 → '7,560억원'."""
    if x is None:
        return "-"
    sign, a = ("-" if x < 0 else ""), abs(int(x))
    jo, eok = divmod(a, 10000)
    if jo == 0:
        return f"{sign}{eok:,}억원"
    return f"{sign}{jo:,}조" + (f" {eok:,}억원" if eok else "원")


def fmt_fact(f: dict) -> str:
    def n(x):
        return "-" if x is None else f"{x:,}"

    rows = ["| 항목 | 당분기 | 전분기 | 전년동기 | QoQ(%) | YoY(%) | 상태(QoQ/YoY) |", "|---|---|---|---|---|---|---|"]
    for m, it in f["metrics"].items():
        st = "/".join(x or "-" for x in (it.get("qoq_turn"), it.get("yoy_turn")))
        rows.append(f"| {it['label']} | {won(it['value_eok'])} | {won(it['prev_q_eok'])} | {won(it['prev_y_eok'])} | "
                    f"{n(it['qoq_pct'])} | {n(it['yoy_pct'])} | {st} |")
    if f.get("op_margin_pct") is not None:
        rows.append(f"| 영업이익률(%) | {f['op_margin_pct']} | {n(f.get('op_margin_prev_q_pct'))} | {n(f.get('op_margin_prev_y_pct'))} | "
                    f"{n(f.get('op_margin_qoq_pp'))}%p | {n(f.get('op_margin_yoy_pp'))}%p | - |")
    notes = "".join(f"\n※ {x}" for x in f.get("notes", []))
    return f"{f['company']} {f['period']} ({'연결' if f.get('fs_div') == 'CFS' else '별도'})\n" + "\n".join(rows) + notes


def load_facts(s: State) -> State:
    db = facts_db()
    fact = db[s["company"]][s["period"]]
    g = kgm.load()
    ctx = kgm.context(g, s["company"])
    peer_facts = [db[p][s["period"]] for p in ctx.get("peers", []) if s["period"] in db.get(p, {})]
    return {"fact": fact, "peer_facts": peer_facts, "kg_ctx": ctx, "attempts": 0, "history": []}


def retrieve(s: State) -> State:
    f, ctx = s["fact"], s.get("kg_ctx", {})
    op = f["metrics"].get("op_income", {})
    trend = "증가" if (op.get("yoy_pct") or 0) > 0 or op.get("yoy_turn") == "흑자전환" else "감소"
    prods = ", ".join(p for sg in ctx.get("segments", [])[:3] for p in sg["products"][:2])
    queries = [
        f"영업이익 {trend} 요인과 수익성 변화",
        f"주요 제품 {prods} 수요와 시장 동향" if prods else "주요 제품 수요와 시장 동향",
        "원재료 가격 동향과 원가",
    ]
    seen, out = set(), []
    for q in queries:
        for c in retriever().search(q, company=s["company"], k=3):
            key = "".join(c["text"].split())[:200]  # 보고서가 달라도 본문이 같으면 중복
            if key not in seen:
                seen.add(key)
                out.append(c)
    return {"sources": out[:6]}


def _prompt(s: State) -> str:
    src = "\n\n".join(f"[S{i + 1}] ({c['report']} · {c['section']})\n{c['text'][:900]}" for i, c in enumerate(s["sources"]))
    peers = "\n\n".join(fmt_fact(p) for p in s.get("peer_facts", []))
    ctx = s.get("kg_ctx", {})
    graph = json.dumps({k: ctx.get(k) for k in ("industry", "segments", "raw_materials", "relations")}, ensure_ascii=False)
    p = (f"[팩트 테이블]\n{fmt_fact(s['fact'])}\n\n"
         f"[동종사 팩트 테이블] (비교에 쓸 수 있음)\n{peers or '없음'}\n\n"
         f"[지식그래프: 사업 구조]\n{graph}\n\n"
         f"[근거 문서]\n{src}\n\n"
         f"{s['company']}의 {s['period']} 실적 코멘트를 작성하라.")
    if s.get("report") and not s["report"]["passed"]:
        p += ("\n\n[이전 초안]\n" + s["draft"] + "\n\n[검증기가 찾은 오류 — 모두 고쳐서 다시 작성]\n- " + "\n- ".join(s["report"]["issues"]))
    return p


def draft(s: State) -> State:
    text = llm.generate(_prompt(s), system=SYSTEM, temperature=0.4)
    return {"draft": text, "attempts": s.get("attempts", 0) + 1}


def check(s: State) -> State:
    rep = verify(s["draft"], s["fact"], s.get("peer_facts"), sources=[c["text"][:900] for c in s.get("sources", [])])
    hist = s.get("history", []) + [{"attempt": s["attempts"], "draft": s["draft"], "report": rep}]
    return {"report": rep, "history": hist}


def route(s: State) -> str:
    if s["report"]["passed"] or s["attempts"] > MAX_REVISIONS:
        return "done"
    return "revise"


def build_graph():
    g = StateGraph(State)
    g.add_node("load_facts", load_facts)
    g.add_node("retrieve", retrieve)
    g.add_node("draft", draft)
    g.add_node("verify", check)
    g.set_entry_point("load_facts")
    g.add_edge("load_facts", "retrieve")
    g.add_edge("retrieve", "draft")
    g.add_edge("draft", "verify")
    g.add_conditional_edges("verify", route, {"revise": "draft", "done": END})
    return g.compile()


_app = None


def run(company: str, period: str) -> dict[str, Any]:
    global _app
    if _app is None:
        _app = build_graph()
    out = _app.invoke({"company": company, "period": period})
    return {
        "company": company, "period": period, "comment": out["draft"], "verification": out["report"],
        "attempts": out["attempts"], "history": out["history"],
        "sources": [{k: c[k] for k in ("id", "report", "section", "rcept_no")} | {"text": c["text"][:400]} for c in out["sources"]],
        "fact": out["fact"], "kg": out.get("kg_ctx", {}),
    }


# ---- 비교용 베이스라인: LLM 에게 원천 숫자만 주고 계산까지 맡긴다 (검증 없음) ----
BASELINE_SYSTEM = "너는 증권사 리서치센터의 실적 코멘트 작성 보조 AI다. 투자의견·목표주가는 쓰지 않는다. 형식: 한 줄 제목 + '- '로 시작하는 4~6개 문장."


def baseline(company: str, period: str, raw_rows: str) -> str:
    p = (f"아래는 DART 에서 받은 {company}의 정기보고서 주요 계정 원천 데이터(단위: 원)다. "
         f"분기보고서의 thstrm_amount 는 해당 분기 3개월, thstrm_add_amount 는 누적, 사업보고서의 thstrm_amount 는 연간 금액이다. "
         f"frmtrm_amount·frmtrm_add_amount 는 같은 보고서에 실린 전년 동기 비교 수치(과거 실적 재작성 반영)다.\n\n"
         f"{raw_rows}\n\n{company}의 {period} 실적 코멘트를 작성하라. 매출액·영업이익·순이익의 금액, 전년동기 대비(YoY)와 전분기 대비(QoQ) 증감률, 영업이익률을 포함하라.")
    return llm.generate(p, system=BASELINE_SYSTEM, temperature=0.4)


LABELS = LABEL
