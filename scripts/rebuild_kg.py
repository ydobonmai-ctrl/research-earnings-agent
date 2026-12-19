"""지식그래프만 다시 추출·생성 (scripts/build.py 의 4단계와 같음)."""
import json, sys
from pathlib import Path
sys.path.insert(0, "src")
from ragent import kg
DATA = Path("data")
chunks = [json.loads(l) for l in open(DATA / "chunks.jsonl", encoding="utf-8")]
comps = list(kg.INDUSTRY)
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
    print(f"KG {name}: 제안 {stats[name]['proposed']} / 채택 {stats[name]['accepted']}")
g = kg.build(exts)
kg.save(g)
(DATA / "kg_extractions.json").write_text(json.dumps({"extractions": exts, "stats": stats}, ensure_ascii=False, indent=1), encoding="utf-8")
(DATA / "kg.cypher").write_text(kg.to_cypher(g), encoding="utf-8")
print(f"그래프: 노드 {g.number_of_nodes()} / 관계 {g.number_of_edges()}")
