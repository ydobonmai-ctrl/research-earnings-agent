"""Lambda 배포 묶음(lambda/dist.zip) 생성: 검증기 코드 + 22개 사례의 팩트·동종사 팩트·근거 원문."""
import json
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "lambda" / "build"
sys.path.insert(0, str(ROOT / "src"))


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    (OUT / "ragent").mkdir(parents=True)
    for f in ("verify.py", "financials.py"):
        shutil.copy(ROOT / "src" / "ragent" / f, OUT / "ragent" / f)
    (OUT / "ragent" / "__init__.py").write_text("", encoding="utf-8")
    # 수집 모듈은 검증에 필요 없음 (requests 의존 제거)
    (OUT / "ragent" / "dart.py").write_text("", encoding="utf-8")
    shutil.copy(ROOT / "lambda" / "handler.py", OUT / "handler.py")

    db = json.loads((ROOT / "data" / "facts.json").read_text(encoding="utf-8"))
    cases = json.loads((ROOT / "data" / "eval" / "cases.json").read_text(encoding="utf-8"))
    from ragent import kg
    g = kg.load()
    import chromadb
    col = chromadb.PersistentClient(str(ROOT / "data" / "chroma")).get_collection("filings_bge_m3")
    docs = col.get(include=["documents"])["documents"]

    def full_text(prefix: str) -> str:
        """평가 기록엔 근거 원문 앞부분만 저장돼 있어, 벡터 DB에서 전체 문단을 찾아 쓴다."""
        hit = next((d for d in docs if d.startswith(prefix[:300])), None)
        if hit is None:
            raise SystemExit(f"원문을 찾지 못함: {prefix[:40]}")
        return hit

    out = {}
    for c in cases:
        comp, per = c["company"], c["period"]
        peers = kg.context(g, comp).get("peers", [])
        out[f"{comp}|{per}"] = {
            "fact": db[comp][per],
            "peer_facts": [db[p][per] for p in peers if per in db.get(p, {})],
            "sources": [full_text(s["text"])[:900] for s in c["agent"]["sources"]],
        }
    (OUT / "cases.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    zp = ROOT / "lambda" / "dist.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for p in OUT.rglob("*"):
            if p.is_file():
                z.write(p, p.relative_to(OUT))
    print(f"{zp} {zp.stat().st_size // 1024}KB, 사례 {len(out)}건")


if __name__ == "__main__":
    main()
