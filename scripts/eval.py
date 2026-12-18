"""평가: '검증 없는 LLM'(베이스라인) vs '검증 루프 에이전트'.

두 방식 모두 같은 검증기로 채점한다. 숫자 하나하나가 코드로 계산한 팩트와 맞는지 센다.
사용: python scripts/eval.py --period 2026Q3 [--period 2026Q2]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ragent import agent, dart, financials  # noqa: E402
from ragent.config import DATA  # noqa: E402
from ragent.verify import verify  # noqa: E402


def raw_rows(corp_code: str, period: str) -> str:
    """베이스라인에 주는 원천 데이터: 당분기·전분기·전년동기 계산에 필요한 보고서 원문 행."""
    y, q = int(period[:4]), int(period[-1])
    need = {(y, q), (y - 1, q), financials.prev_q(y, q)}
    if q == 4:
        need |= {(y, 3), (y - 1, 3)}
    if q == 1:
        need |= {(y - 1, 3)}
    lines = []
    for yy, qq in sorted(need):
        rows = dart.key_accounts(corp_code, yy, qq)
        for r in rows:
            if r.get("account_nm") in ("매출액", "영업이익", "당기순이익", "수익(매출액)", "영업수익", "당기순이익(손실)", "분기순이익", "반기순이익") \
                    and r.get("fs_div") == "CFS":
                lines.append(f"{yy}년 {dart.REPRT[qq]}({'사업보고서' if qq == 4 else f'{qq}분기 보고서'}) {r['account_nm']}: "
                             f"thstrm_amount={r.get('thstrm_amount')}, thstrm_add_amount={r.get('thstrm_add_amount')}, "
                             f"frmtrm_amount={r.get('frmtrm_amount')}, frmtrm_add_amount={r.get('frmtrm_add_amount')}")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--period", action="append", required=True)
    ap.add_argument("--companies", nargs="*")
    a = ap.parse_args()

    db = agent.facts_db()
    codes = dart.corp_codes()
    rows, cases, skipped = [], [], []
    for period in a.period:
        for comp in a.companies or list(db):
            if period not in db.get(comp, {}):
                continue
            fact = db[comp][period]
            t0 = time.time()
            try:
                base = agent.baseline(comp, period, raw_rows(codes[comp]["corp_code"], period))
                rb = verify(base, fact)
                r = agent.run(comp, period)
            except Exception as e:  # 일시 장애는 건너뛰고 기록
                print(f"건너뜀 {comp} {period}: {str(e)[:120]}", flush=True)
                skipped.append({"company": comp, "period": period, "error": str(e)[:200]})
                continue
            ra = r["verification"]
            first = r["history"][0]["report"]
            rows.append({"company": comp, "period": period,
                         "base_numbers": rb["n_numbers"], "base_bad": rb["n_bad"],
                         "agent_first_numbers": first["n_numbers"], "agent_first_bad": first["n_bad"],
                         "agent_numbers": ra["n_numbers"], "agent_bad": ra["n_bad"],
                         "agent_passed": ra["passed"], "attempts": r["attempts"],
                         "agent_issues": len(ra["issues"]), "sec": round(time.time() - t0, 1)})
            cases.append({"company": comp, "period": period, "baseline": base, "baseline_report": rb, "agent": r})
            print(rows[-1], flush=True)

    def rate(bad, n):
        return round(100 * bad / n, 1) if n else 0.0

    tot = {k: sum(r[k] for r in rows) for k in ("base_numbers", "base_bad", "agent_first_numbers", "agent_first_bad", "agent_numbers", "agent_bad")}
    summary = {
        "cases": len(rows),
        "baseline_error_rate_pct": rate(tot["base_bad"], tot["base_numbers"]),
        "agent_first_draft_error_rate_pct": rate(tot["agent_first_bad"], tot["agent_first_numbers"]),
        "agent_final_error_rate_pct": rate(tot["agent_bad"], tot["agent_numbers"]),
        "agent_pass_rate_pct": round(100 * sum(r["agent_passed"] for r in rows) / max(len(rows), 1), 1),
        "avg_attempts": round(sum(r["attempts"] for r in rows) / max(len(rows), 1), 2),
        "totals": tot,
        "skipped": skipped,
    }
    out = DATA / "eval"
    out.mkdir(exist_ok=True)
    (out / "summary.json").write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "cases.json").write_text(json.dumps(cases, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
