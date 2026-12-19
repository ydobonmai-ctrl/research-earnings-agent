"""실적 보도자료·컨퍼런스콜 스크립트 원문 수집 → data/raw/guidance/ (git 제외).

원문은 저장소에 올리지 않는다. 추출 결과에는 짧은 인용과 출처 URL만 남긴다.
"""
import json, re, sys
from html.parser import HTMLParser
from pathlib import Path
import requests

OUT = Path("data/raw/guidance"); OUT.mkdir(parents=True, exist_ok=True)
SRC = Path("data/guidance_sources.json")

class Text(HTMLParser):
    SKIP = {"script", "style", "nav", "header", "footer", "noscript"}
    def __init__(self):
        super().__init__(); self.out = []; self.skip = 0
    def handle_starttag(self, tag, a):
        if tag in self.SKIP: self.skip += 1
        if tag in ("p", "br", "li", "h1", "h2", "h3", "tr", "div"): self.out.append("\n")
    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip: self.skip -= 1
    def handle_data(self, d):
        if not self.skip: self.out.append(d)

def html_text(html: str) -> str:
    p = Text(); p.feed(html)
    t = "".join(p.out)
    t = re.sub(r"[ \t\xa0]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n", t).strip()

def pdf_text(data: bytes) -> str:
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(data)
    return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))

def main(keys=None):
    src = json.loads(SRC.read_text(encoding="utf-8"))
    for key, meta in src.items():
        if keys and key not in keys: continue
        f = OUT / (key.replace("|", "_") + ".txt")
        if f.exists() and not keys: continue
        try:
            r = requests.get(meta["url"], headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130 Safari/537.36", "Accept-Language": "ko"}, timeout=30)
            r.raise_for_status()
        except Exception as e:
            print(key, "실패", type(e).__name__, getattr(getattr(e, "response", None), "status_code", ""))
            continue
        if not r.encoding or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding
        t = pdf_text(r.content) if meta["url"].lower().endswith(".pdf") else html_text(r.text)
        f.write_text(t, encoding="utf-8")
        print(key, len(t), "전망" in t or "예상" in t)

if __name__ == "__main__":
    main(sys.argv[1:] or None)
