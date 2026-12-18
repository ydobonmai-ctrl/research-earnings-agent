"""전체 데이터 파이프라인: DART 수집 → 팩트 테이블 → 청크/벡터 색인 → 지식그래프.

사용: python scripts/build.py [--skip-kg] [--skip-index]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ragent import corpus, dart, financials, kg  # noqa: E402
from ragent.config import DATA, FACTS_PATH, UNIVERSE  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-kg", action="store_true")
    ap.add_argument("--skip-index", action="store_true")
    ap.add_argument("--facts-only", action="store_true")
    a = ap.parse_args()

    codes = dart.corp_codes()
    comps = {n: codes[n]["corp_code"] for n in UNIVERSE}
    print("기업 코드:", comps)

    # 1) 팩트 테이블
    facts, checks = {}, {}
    for name, cc in comps.items():
        cf = financials.load_company(name, cc, range(2024, 2027))
        facts[name] = {}
        for k in cf.quarters:
            y, q = int(k[:4]), int(k[-1])
            d = financials.derive(cf, y, q)
            if d:
                facts[name][k] = d
        checks[name] = cf.checks
        bad = [c for c in cf.checks if not c["ok"]]
        print(f"{name}: 분기 {sorted(cf.quarters)} / 정합성 점검 {len(cf.checks)}건, 불일치 {len(bad)}건")
    FACTS_PATH.write_text(json.dumps(facts, ensure_ascii=False, indent=1), encoding="utf-8")
    (DATA / "checks.json").write_text(json.dumps(checks, ensure_ascii=False, indent=1), encoding="utf-8")

    if a.facts_only:
        return

    # 2) 공시 원문 청크
    chunks = corpus.build_chunks(comps, "20250101", date.today().strftime("%Y%m%d"))
    print(f"청크 {len(chunks)}개")

    # 3) 벡터 색인
    if not a.skip_index:
        from ragent.rag import Retriever
        print("새로 색인:", Retriever().index())

    # 4) 지식그래프
    if not a.skip_kg:
        exts, stats = {}, {}
        for name in comps:
            cs = [c for c in chunks if c["company"] == name and "사업보고서" in c["report"]] or [c for c in chunks if c["company"] == name]
            cache = DATA / "kg_cache" / f"{name}.json"
            if cache.exists():
                exts[name], stats[name] = json.loads(cache.read_text(encoding="utf-8"))
            else:
                exts[name], stats[name] = kg.extract(name, cs)
                cache.parent.mkdir(exist_ok=True)
                cache.write_text(json.dumps([exts[name], stats[name]], ensure_ascii=False), encoding="utf-8")
            print(f"KG {name}: 제안 {stats[name]['proposed']} / 채택 {stats[name]['accepted']} / 기각 {stats[name]['rejected']}")
        g = kg.build(exts)
        kg.save(g)
        (DATA / "kg_extractions.json").write_text(json.dumps({"extractions": exts, "stats": stats}, ensure_ascii=False, indent=1), encoding="utf-8")
        (DATA / "kg.cypher").write_text(kg.to_cypher(g), encoding="utf-8")
        print(f"그래프: 노드 {g.number_of_nodes()} / 관계 {g.number_of_edges()}")


if __name__ == "__main__":
    main()
