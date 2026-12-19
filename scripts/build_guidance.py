"""경영진 발언 추출·판정 실행: python scripts/build_guidance.py"""
import json, sys
from collections import Counter
sys.path.insert(0, "src")
from ragent import guidance, llm

facts = {k: v["fact"] for k, v in json.load(open("lambda/build/cases.json", encoding="utf-8")).items()}
out = guidance.run(facts)
st = out["statements"]
print("발언", len(st), "| 기업", len({s["company"] for s in st}))
print("최종 판정", Counter(s["final"] for s in st))
judged = [s for s in st if s["check"]["verdict"] in ("맞음", "틀림")]
print("LLM·숫자표 판정", len(judged), "| 사람 검토로 바뀐 것", sum(1 for s in st if "review" in s))
print("판정 방식", Counter(s["check"].get("by") for s in judged))
print("LLM", llm.stats)
