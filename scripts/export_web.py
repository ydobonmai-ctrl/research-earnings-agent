"""저장된 평가 결과를 정적 데모 사이트용 JSON 으로 내보낸다 (API 호출 없음).

사용: python scripts/export_web.py  →  web/data.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ragent import kg  # noqa: E402
from ragent.agent import won  # noqa: E402
from ragent.config import DATA  # noqa: E402


def slim_report(r: dict) -> dict:
    return {
        "passed": r["passed"], "n_numbers": r["n_numbers"], "n_ok": r["n_ok"], "n_bad": r["n_bad"],
        "issues": r["issues"],
        "claims": [{"text": c["text"], "status": c["status"], "matched": c.get("matched")} for c in r["claims"]],
    }


def fact_rows(f: dict) -> dict:
    rows = []
    for it in f["metrics"].values():
        rows.append({"label": it["label"], "cur": won(it["value_eok"]), "prev_q": won(it["prev_q_eok"]),
                     "prev_y": won(it["prev_y_eok"]), "qoq": it["qoq_pct"], "yoy": it["yoy_pct"],
                     "turn": "/".join(x or "-" for x in (it.get("qoq_turn"), it.get("yoy_turn")))})
    return {"rows": rows, "op_margin": [f.get("op_margin_pct"), f.get("op_margin_prev_q_pct"), f.get("op_margin_prev_y_pct"),
                                        f.get("op_margin_qoq_pp"), f.get("op_margin_yoy_pp")],
            "notes": f.get("notes", []), "fs": "연결" if f.get("fs_div") == "CFS" else "별도", "rcept_no": f.get("rcept_no")}


def main():
    cases = json.loads((DATA / "eval" / "cases.json").read_text(encoding="utf-8"))
    summary = json.loads((DATA / "eval" / "summary.json").read_text(encoding="utf-8"))
    checks = json.loads((DATA / "checks.json").read_text(encoding="utf-8"))
    g = kg.load()
    out = {"summary": summary["summary"], "rows": summary["rows"], "cases": [], "kg": {}, "checks": {},
           "graph": {"nodes": g.number_of_nodes(), "edges": g.number_of_edges()}}
    for c in cases:
        a = c["agent"]
        out["cases"].append({
            "company": c["company"], "period": c["period"],
            "agent": {"comment": a["comment"], "report": slim_report(a["verification"]), "attempts": a["attempts"],
                      "history": [{"attempt": h["attempt"], "draft": h["draft"], "issues": h["report"]["issues"]} for h in a["history"]],
                      "sources": [{k: s[k] for k in ("report", "section", "rcept_no", "text")} for s in a["sources"]]},
            "baseline": {"comment": c["baseline"], "report": slim_report(c["baseline_report"])},
            "fact": fact_rows(a["fact"]),
        })
    for comp in {c["company"] for c in cases}:
        out["kg"][comp] = kg.context(g, comp)
        cs = checks.get(comp, [])
        out["checks"][comp] = {"n": len(cs), "bad": sum(not x["ok"] for x in cs)}
    web = ROOT / "web"
    web.mkdir(exist_ok=True)
    (web / "data.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"web/data.json: 사례 {len(out['cases'])}건, {(web / 'data.json').stat().st_size // 1024}KB")


if __name__ == "__main__":
    main()
