"""DART 주요계정 → 분기 단독 실적과 파생 지표(결정론적 계산).

LLM 은 숫자를 계산하지 않는다. 모든 수치는 여기서 계산해 '팩트 테이블'로 넘긴다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import dart

METRICS = {
    "revenue": ("매출액", ("매출액", "수익(매출액)", "영업수익", "매출", "순영업수익")),
    "op_income": ("영업이익", ("영업이익", "영업이익(손실)")),
    "net_income": ("순이익", ("당기순이익", "당기순이익(손실)", "분기순이익", "반기순이익",
                             "분기순이익(손실)", "반기순이익(손실)", "연결당기순이익")),
}
LABEL = {k: v[0] for k, v in METRICS.items()}


def _num(s: str | None) -> float | None:
    if s is None:
        return None
    s = s.replace(",", "").strip()
    if s in ("", "-"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _pick(rows: list[dict], names: tuple[str, ...]) -> dict | None:
    for fs in ("CFS", "OFS"):  # 연결 우선
        for nm in names:
            for r in rows:
                if r.get("fs_div") == fs and r.get("account_nm", "").replace(" ", "") == nm.replace(" ", ""):
                    return r
    return None


def qkey(y: int, q: int) -> str:
    return f"{y}Q{q}"


def prev_q(y: int, q: int) -> tuple[int, int]:
    return (y, q - 1) if q > 1 else (y - 1, 4)


@dataclass
class CompanyFacts:
    name: str
    corp_code: str
    fs_div: str = "CFS"
    quarters: dict[str, dict] = field(default_factory=dict)   # "2026Q3" -> {metric: 억원}
    checks: list[dict] = field(default_factory=list)          # 원천 데이터 정합성 점검 기록
    sources: dict[str, str] = field(default_factory=dict)     # "2026Q3" -> rcept_no
    # 당분기 보고서에 함께 실린 '전년 동기' 값 (재작성·재분류가 반영된 기준)
    prev_y_restated: dict[str, dict] = field(default_factory=dict)
    # 앞 분기가 재작성되어 전분기 비교가 불가능한 (분기, 지표)
    qoq_blocked: set = field(default_factory=set)
    # 보고서에 실린 누적 금액(당기 누적, 전년 동기 누적) — 재작성이 반영된 값
    cum_reported: dict[str, dict] = field(default_factory=dict)
    cum_prev_reported: dict[str, dict] = field(default_factory=dict)


def load_company(name: str, corp_code: str, years: range) -> CompanyFacts:
    cf = CompanyFacts(name=name, corp_code=corp_code)
    cum: dict[tuple[int, int], dict] = {}       # 당기 누적 (분기 보고서 기준)
    frm_cum: dict[tuple[int, int], dict] = {}   # 전년 동기 누적 (당기 보고서에 실린 값)
    for y in years:
        for q in (1, 2, 3, 4):
            rows = dart.key_accounts(corp_code, y, q)
            if not rows:
                continue
            vals: dict[str, float] = {}
            cvals: dict[str, float] = {}
            frm: dict[str, float] = {}
            fcum: dict[str, float] = {}
            for m, (_, names) in METRICS.items():
                r = _pick(rows, names)
                if not r:
                    continue
                cf.fs_div = r.get("fs_div", cf.fs_div)
                cf.sources[qkey(y, q)] = r.get("rcept_no", "")
                cur, add = _num(r.get("thstrm_amount")), _num(r.get("thstrm_add_amount"))
                fcur, fadd = _num(r.get("frmtrm_amount")), _num(r.get("frmtrm_add_amount"))
                if q == 4:
                    cvals[m] = cur      # 연간
                    fcum[m] = fcur      # 전년 연간
                else:
                    vals[m] = cur                     # 3개월
                    cvals[m] = add if add is not None else cur
                    if fcur is not None:
                        frm[m] = fcur                 # 전년 동기 3개월
                    fcum[m] = fadd if fadd is not None else fcur
            cum[(y, q)], frm_cum[(y, q)] = cvals, fcum
            if q in (2, 3):
                cf.cum_reported[qkey(y, q)] = {m: v / 1e8 for m, v in cvals.items() if v is not None}
                cf.cum_prev_reported[qkey(y, q)] = {m: v / 1e8 for m, v in fcum.items() if v is not None}
            if q == 4:
                prev, fprev = cum.get((y, 3), {}), frm_cum.get((y, 3), {})
                for m, annual in cvals.items():
                    if annual is not None and prev.get(m) is not None:
                        vals[m] = annual - prev[m]    # 4분기 = 연간 - 3분기 누적
                    if fcum.get(m) is not None and fprev.get(m) is not None:
                        frm[m] = fcum[m] - fprev[m]   # 전년 4분기도 같은 방식 (재작성 기준)
            if vals:
                cf.quarters[qkey(y, q)] = {m: v / 1e8 for m, v in vals.items() if v is not None}
            if frm:
                cf.prev_y_restated[qkey(y, q)] = {m: v / 1e8 for m, v in frm.items() if v is not None}
            # 정합성 점검: 3개월 합계 == 누적. 어긋나면 앞 분기가 재작성된 것 → 전분기 비교 차단
            if q in (2, 3):
                for m in METRICS:
                    qs = [cf.quarters.get(qkey(y, i), {}).get(m) for i in range(1, q + 1)]
                    c = cvals.get(m)
                    if None not in qs and c is not None:
                        diff = abs(sum(qs) - c / 1e8)
                        ok = diff < 1.0
                        cf.checks.append({"period": qkey(y, q), "metric": m, "rule": "분기 합계 = 누적",
                                          "diff_eok": round(diff, 2), "ok": ok})
                        if not ok:
                            cf.qoq_blocked.add((qkey(y, q), m))
    return cf


MAX_PCT = 1000.0


def _pct(a: float | None, b: float | None) -> float | None:
    if a is None or b is None or b <= 0 or a < 0:
        return None  # 기준값이 0·적자이거나 적자로 돌아선 경우 증감률 대신 상태 표현(적자전환 등)을 쓴다
    return (a - b) / b * 100


def _turn(a: float | None, b: float | None) -> str | None:
    if a is None or b is None:
        return None
    if b < 0 <= a:
        return "흑자전환"
    if b >= 0 > a:
        return "적자전환"
    if a < 0 and b < 0:
        return "적자축소" if a > b else "적자확대"
    return None


def derive(cf: CompanyFacts, y: int, q: int) -> dict | None:
    """특정 분기의 팩트 테이블. 모든 숫자는 반올림된 '표시값'까지 함께 제공."""
    cur = cf.quarters.get(qkey(y, q))
    if not cur:
        return None
    py, pq = prev_q(y, q)
    k = qkey(y, q)
    prv = dict(cf.quarters.get(qkey(py, pq), {}))
    for m in list(prv):
        if (k, m) in cf.qoq_blocked:
            prv.pop(m)  # 재작성 전 숫자와 비교하지 않는다
    # 전년 동기는 당분기 보고서의 비교 수치(재작성 기준)를 우선, 없으면 과거 보고서 값
    yoy = {**cf.quarters.get(qkey(y - 1, q), {}), **cf.prev_y_restated.get(k, {})}
    f: dict = {"company": cf.name, "period": k, "fs_div": cf.fs_div,
               "rcept_no": cf.sources.get(k), "metrics": {},
               "notes": [f"{LABEL[m]}: 앞 분기 재작성으로 전분기 비교 불가" for (kk, m) in sorted(cf.qoq_blocked) if kk == k]}
    for m in METRICS:
        a = cur.get(m)
        if a is None:
            continue
        item = {"label": LABEL[m], "value_eok": round(a), "prev_q_eok": _r(prv.get(m)), "prev_y_eok": _r(yoy.get(m)),
                "qoq_pct": _r1(_pct(a, prv.get(m))), "yoy_pct": _r1(_pct(a, yoy.get(m))),
                "qoq_turn": _turn(a, prv.get(m)), "yoy_turn": _turn(a, yoy.get(m))}
        for key, lab in (("qoq_pct", "전분기"), ("yoy_pct", "전년동기")):
            if item[key] is not None and abs(item[key]) > MAX_PCT:
                item[key] = None  # 기준값이 너무 작아 증감률이 의미 없음
                f["notes"].append(f"{LABEL[m]}: {lab} 기준값이 작아 증감률 대신 금액 비교 권장")
        f["metrics"][m] = item
    # 누적(연초~당분기) 실적: 코멘트 표에는 싣지 않고, 누적값을 언급한 문장의 검증에만 쓴다
    ytd: dict = {}
    for m in METRICS:
        cy = [cf.quarters.get(qkey(y, i), {}).get(m) for i in range(1, q + 1)]
        py_ = [cf.quarters.get(qkey(y - 1, i), {}).get(m) for i in range(1, q + 1)]
        rep_a, rep_b = cf.cum_reported.get(k, {}).get(m), cf.cum_prev_reported.get(k, {}).get(m)
        if q > 1 and (rep_a is not None or all(v is not None for v in cy)):
            # 보고서 누적값(재작성 반영)을 우선, 없으면 분기 합계
            a = rep_a if rep_a is not None else sum(cy)
            b = rep_b if rep_b is not None else (sum(py_) if all(v is not None for v in py_) else None)
            ytd[m] = {"value_eok": round(a), "prev_y_eok": _r(b), "yoy_pct": _r1(_pct(a, b))}
    if "revenue" in ytd and "op_income" in ytd and ytd["revenue"]["value_eok"] > 0:
        ytd["op_margin_pct"] = _r1(ytd["op_income"]["value_eok"] / ytd["revenue"]["value_eok"] * 100)
    f["ytd"] = ytd
    rev, op = cur.get("revenue"), cur.get("op_income")
    if rev and op is not None and rev > 0:
        om = op / rev * 100
        f["op_margin_pct"] = _r1(om)
        prv_om = _margin(prv)
        yoy_om = _margin(yoy)
        f["op_margin_prev_q_pct"] = _r1(prv_om)
        f["op_margin_prev_y_pct"] = _r1(yoy_om)
        f["op_margin_yoy_pp"] = _r1(om - yoy_om) if yoy_om is not None else None
        f["op_margin_qoq_pp"] = _r1(om - prv_om) if prv_om is not None else None
    return f


def _margin(d: dict) -> float | None:
    r, o = d.get("revenue"), d.get("op_income")
    return o / r * 100 if r and o is not None and r > 0 else None


def _r(x):
    return None if x is None else round(x)


def _r1(x):
    return None if x is None else round(x, 1)


def allowed_numbers(fact: dict) -> list[dict]:
    """팩트 테이블에서 본문에 등장해도 되는 숫자 목록 (검증기가 사용)."""
    out = []
    for m, it in fact["metrics"].items():
        for k in ("value_eok", "prev_q_eok", "prev_y_eok"):
            if it.get(k) is not None:
                out.append({"kind": "amount", "value": float(it[k]), "ref": f"{m}.{k}"})
        for k in ("qoq_pct", "yoy_pct"):
            if it.get(k) is not None:
                out.append({"kind": "pct", "value": float(it[k]), "ref": f"{m}.{k}"})
        # 흑자→적자 전환은 표에 증감률을 싣지 않지만, 산술적으로 맞는 값을 쓴 것은 오류로 세지 않는다
        for k, base in (("qoq_pct", "prev_q_eok"), ("yoy_pct", "prev_y_eok")):
            b = it.get(base)
            if it.get(k) is None and b and b > 0:  # 흑자→적자 전환, 또는 1,000% 초과로 표에서 비운 값
                out.append({"kind": "pct", "value": round((it["value_eok"] - b) / b * 100, 1), "ref": f"{m}.{k}(전환)"})
    for m, it in fact.get("ytd", {}).items():
        if m == "op_margin_pct":
            if it is not None:
                out.append({"kind": "pct", "value": float(it), "ref": "ytd.op_margin_pct"})
            continue
        for k in ("value_eok", "prev_y_eok", "yoy_pct"):
            if it.get(k) is not None:
                out.append({"kind": "pct" if k == "yoy_pct" else "amount", "value": float(it[k]), "ref": f"ytd.{m}.{k}"})
    for k in ("op_margin_pct", "op_margin_prev_q_pct", "op_margin_prev_y_pct"):
        if fact.get(k) is not None:
            out.append({"kind": "pct", "value": float(fact[k]), "ref": k})
    for k in ("op_margin_yoy_pp", "op_margin_qoq_pp"):
        if fact.get(k) is not None:
            out.append({"kind": "pp", "value": float(fact[k]), "ref": k})
    return out
