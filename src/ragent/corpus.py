"""정기보고서 원문(XML) → '사업의 내용' 섹션 텍스트 → 검색용 청크."""
from __future__ import annotations

import html
import json
import re

from . import dart
from .config import CHUNKS_PATH

SECTION_RE = re.compile(r"<SECTION-(\d)[^>]*>(.*?)</SECTION-\1>", re.S)
TITLE_RE = re.compile(r"<TITLE[^>]*>(.*?)</TITLE>", re.S)


def _decode(b: bytes) -> str:
    for enc in ("utf-8", "cp949", "euc-kr"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", errors="ignore")


def _to_text(xml: str) -> str:
    xml = re.sub(r"</(TD|TH|TE|TU)>", " | ", xml)
    xml = re.sub(r"</(P|TR|TITLE|TABLE)>|<BR\s*/?>", "\n", xml, flags=re.I)
    xml = re.sub(r"<[^>]+>", "", xml)
    xml = html.unescape(xml)
    lines = [re.sub(r"[ \t\u00a0]+", " ", l).strip(" |") for l in xml.splitlines()]
    out, blank = [], 0
    for l in lines:
        if not l:
            blank += 1
            if blank > 1:
                continue
        else:
            blank = 0
        out.append(l)
    return "\n".join(out).strip()


def business_sections(rcept_no: str) -> list[tuple[str, str]]:
    """'II. 사업의 내용' 하위 섹션 [(제목, 본문)]."""
    files = dart.document(rcept_no)
    main = max(files.values(), key=len)  # 본문 파일이 가장 크다
    xml = _decode(main)
    for m in SECTION_RE.finditer(xml):
        if m.group(1) != "1":
            continue
        t = TITLE_RE.search(m.group(2))
        if not t or "사업의 내용" not in _to_text(t.group(1)):
            continue
        body = m.group(2)
        subs = list(re.finditer(r"<SECTION-2[^>]*>(.*?)</SECTION-2>", body, re.S))
        if not subs:
            return [("사업의 내용", _to_text(body))]
        out = []
        for s in subs:
            tt = TITLE_RE.search(s.group(1))
            title = _to_text(tt.group(1)) if tt else "사업의 내용"
            text = _to_text(TITLE_RE.sub("", s.group(1), count=1))
            if len(text) > 80:
                out.append((title, text))
        return out
    return []


def latest_reports(corp_code: str, start: str, end: str) -> list[dict]:
    """가장 최근 사업보고서 1건 + 가장 최근 분기/반기보고서 1건."""
    rows = dart.filings(corp_code, start, end)
    picked: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: r["rcept_dt"], reverse=True):
        nm = r["report_nm"]
        kind = "사업보고서" if "사업보고서" in nm else ("분기·반기보고서" if ("분기보고서" in nm or "반기보고서" in nm) else None)
        if kind and kind not in picked:
            picked[kind] = r
    return list(picked.values())


def chunk(text: str, size: int = 1100, overlap: int = 150) -> list[str]:
    paras = [p for p in text.split("\n") if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        if len(cur) + len(p) + 1 > size and cur:
            chunks.append(cur)
            cur = cur[-overlap:] + "\n" + p
        else:
            cur = f"{cur}\n{p}" if cur else p
        while len(cur) > size * 1.6:  # 아주 긴 표 한 줄
            chunks.append(cur[:size])
            cur = cur[size - overlap:]
    if cur.strip():
        chunks.append(cur)
    return chunks


def build_chunks(companies: dict[str, str], start: str, end: str) -> list[dict]:
    out: list[dict] = []
    for name, corp in companies.items():
        for rep in latest_reports(corp, start, end):
            for title, text in business_sections(rep["rcept_no"]):
                for i, c in enumerate(chunk(text)):
                    out.append({
                        "id": f"{rep['rcept_no']}-{len(out)}",
                        "company": name,
                        "report": rep["report_nm"].strip(),
                        "rcept_no": rep["rcept_no"],
                        "section": title,
                        "text": c,
                    })
    with CHUNKS_PATH.open("w", encoding="utf-8") as f:
        for c in out:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    return out


def load_chunks() -> list[dict]:
    if not CHUNKS_PATH.exists():
        return []
    return [json.loads(l) for l in CHUNKS_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
