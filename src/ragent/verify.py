"""생성된 코멘트를 LLM 없이 규칙으로 검증한다.

1) 숫자: 본문의 금액(조/억)·비율(%)·증감폭(%p)을 모두 뽑아 팩트 테이블과 대조
2) 방향: '12% 감소'처럼 방향어가 붙은 비율은 부호까지 대조
3) 상태어: 흑자전환/적자전환 등은 팩트에 있는 경우에만 허용
   단, [S#]를 인용한 문장의 숫자는 인용한 근거 원문에 같은 숫자가 있으면 허용(예: 공시에 적힌 투자 금액)
4) 근거: 원인을 말하는 문장(…영향, …때문)은 검색 근거 [S#] 인용 필수, 인용 번호는 실제 검색 결과여야 함
5) 최상급: '사상 최대'·'역대'처럼 팩트 테이블 기간으로 확인할 수 없는 표현은 [S#] 인용이 있어야 함
6) 기간: 숫자가 있는 문장에 'YYYY년 N분기'·'N분기'가 적혀 있으면 팩트 테이블의 당분기·전분기·전년동기 중 하나여야 하고,
   전분기·전년동기 표현('대비' 앞이 아닌 것) 바로 뒤의 첫 숫자는 그 기간의 값이어야 함
   (예: '2분기 영업이익은 4,078억원'인데 4,078억원이 3분기 값이면 실패)
   (숫자는 팩트 테이블 기간과 대조하므로, 다른 분기라고 쓰면 숫자가 맞아도 틀린 문장)
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from .financials import allowed_numbers

NEG = ("감소", "하락", "줄", "축소", "악화", "둔화", "역성장")
POS = ("증가", "상승", "늘", "확대", "개선", "성장")
TURN_WORDS = ("흑자전환", "적자전환", "적자축소", "적자확대")
CAUSE_WORDS = ("영향", "때문", "덕분", "기인", "효과", "요인", "견인", "부진으로", "호조로")

AMOUNT_RE = re.compile(
    r"(?P<sign>[-+−△▲▽])?\s*(?:(?P<jo>\d+(?:\.\d+)?)\s*조(?:\s*원)?)?\s*(?:(?P<eok>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*억(?:\s*원)?)?"
)
PCT_RE = re.compile(r"(?P<sign>[-+−△▲▽])?\s*(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?P<unit>%\s*p|%p|%포인트|%P|퍼센트포인트|%)")
SUPERLATIVE_RE = re.compile(r"사상\s*(?:최대|최고|최저|첫)|역대|신기록|최대\s*실적|최고\s*실적|분기\s*최대|창사\s*이래")
CITE_RE = re.compile(r"\[S(\d+)\]")
PERIOD_RE = re.compile(r"(?:(?P<y>\d{4}|\d{2})\s*년\s*(?:도\s*)?)?(?P<q>[1-4])\s*분기(?!\s*보고서)")


PERIOD_NAME = {"cur": "당분기", "prev_q": "전분기", "prev_y": "전년동기"}
COMPARE_RE = re.compile(r"대비|보다|比|비교|에\s*비해")


def _labels(period: str) -> tuple[dict[tuple[int, int], str], dict[int, str]]:
    """팩트 테이블 기간 기준으로 허용되는 (연, 분기) → 당분기/전분기/전년동기, 연도 없이 쓴 'N분기' → 같은 구분."""
    y, q = int(period[:4]), int(period[-1])
    py, pq = (y, q - 1) if q > 1 else (y - 1, 4)
    return {(y, q): "cur", (py, pq): "prev_q", (y - 1, q): "prev_y"}, {q: "cur", pq: "prev_q"}


def ref_period(ref: str) -> str:
    """팩트 참조 이름이 가리키는 기간. 전분기·전년동기 값이 아니면 당분기(증감률·누적 포함)."""
    r = ref.split(":")[-1]
    return "prev_q" if "prev_q" in r else "prev_y" if "prev_y" in r else "cur"


def period_issues(text: str, period: str | None) -> tuple[list[str], set[int], dict[int, list[tuple[int, str]]]]:
    """숫자가 있는 문장의 기간 점검.
    - 팩트 테이블에 없는 기간을 쓴 문장 → (이슈, 문장 번호)
    - 문장 안에서 ‘대비’ 앞이 아닌 기간 표현의 위치 → {문장 번호: [(끝 위치, cur|prev_q|prev_y)]}
      숫자는 바로 앞에 쓴 기간의 값이어야 한다"""
    if not period or not re.fullmatch(r"\d{4}Q[1-4]", period):
        return [], set(), {}
    full, qonly = _labels(period)
    out, bad, subject = [], set(), {}
    for i, sent in enumerate(SENT_RE.split(text)):
        if not extract_claims(sent):
            continue
        subj: list[tuple[int, str]] = []
        for m in PERIOD_RE.finditer(sent):
            q = int(m.group("q"))
            if m.group("y"):
                y = int(m.group("y"))
                y = y + 2000 if y < 100 else y
                label = full.get((y, q))
            else:
                label = qonly.get(q)
            if label is None:
                out.append(f"숫자표에 없는 기간: '{m.group(0).strip()}' (숫자표는 {period[:4]}년 {period[-1]}분기 기준)")
                bad.add(i)
                break
            if not COMPARE_RE.search(re.split(r"[,，]\s|(?:은|는)\s", sent[m.end():m.end() + 25])[0]):  # '2분기 (영업이익 X) 대비'는 비교 대상
                subj.append((m.end(), label))
        if i not in bad and subj:
            subject[i] = subj
    return out, bad, subject


@dataclass
class Claim:
    text: str
    kind: str          # amount | pct | pp
    value: float
    tol: float
    status: str = "unsupported"   # ok | wrong_sign | unsupported
    matched: str | None = None
    after: str = ""               # 숫자 뒤 문맥(‘돌파’ 같은 하한 표현 판별용)


def _decimals(s: str) -> int:
    return len(s.split(".")[1]) if "." in s else 0


def _direction(after: str) -> int:
    after = after[:10]
    n = min((after.find(w) for w in NEG if w in after), default=99)
    p = min((after.find(w) for w in POS if w in after), default=99)
    if n == p == 99:
        return 0
    return -1 if n < p else 1


def extract_claims(text: str) -> list[Claim]:
    claims: list[Claim] = []
    taken: list[tuple[int, int]] = []
    for m in PCT_RE.finditer(text):
        num = float(m.group("num").replace(",", ""))
        unit = m.group("unit").replace(" ", "")
        kind = "pct" if unit == "%" else "pp"
        sign = -1 if m.group("sign") in ("-", "−", "△", "▽") else (1 if m.group("sign") in ("+", "▲") else 0)
        d = sign or _direction(text[m.end():])
        val = num * (d if d else 1)
        c = Claim(m.group(0).strip(), kind, val, 0.5 * 10 ** -_decimals(m.group("num")) + 0.06)
        c.matched = "signed" if d else "abs"
        claims.append(c)
        taken.append(m.span())
    for m in AMOUNT_RE.finditer(text):
        if not (m.group("jo") or m.group("eok")):
            continue
        if any(a <= m.start() < b for a, b in taken):
            continue
        jo = float(m.group("jo")) if m.group("jo") else 0.0
        eok = float(m.group("eok").replace(",", "")) if m.group("eok") else 0.0
        val = jo * 10000 + eok
        if m.group("eok"):
            tol = 0.5 * 10 ** -_decimals(m.group("eok")) + 1.0
        else:
            tol = 5000 * 10 ** -_decimals(m.group("jo"))
        sign = m.group("sign")
        if sign in ("-", "−", "△", "▽"):
            val = -val
        claims.append(Claim(m.group(0).strip(), "amount", val, tol, matched="signed" if sign else "abs", after=text[m.end():m.end() + 6]))
    return claims


def _match(c: Claim, allowed: list[dict]) -> None:
    mode = c.matched
    c.matched = None
    for a in allowed:
        if a["kind"] != c.kind:
            continue
        if abs(c.value - a["value"]) <= c.tol:
            c.status, c.matched = "ok", a["ref"]
            return
    for a in allowed:  # 크기는 맞는데 방향이 틀린 경우
        if a["kind"] == c.kind and abs(abs(c.value) - abs(a["value"])) <= c.tol:
            if mode == "abs":
                c.status, c.matched = "ok", a["ref"]  # 방향 표현이 없으면 크기만 본다
            else:
                c.status, c.matched = "wrong_sign", a["ref"]
            return


LOWER_BOUND_RE = re.compile(r"\s*(?:을|를)?\s*(?:돌파|넘|상회|이상|웃돌)")
SENT_RE = re.compile(r"\n+|(?<=\.)\s+")


def verify(text: str, fact: dict, peer_facts: list[dict] | None = None, n_sources: int = 0,
           sources: list[str] | None = None) -> dict:
    allowed = allowed_numbers(fact)
    for pf in peer_facts or []:
        allowed += [dict(a, ref=f"{pf['company']}:{a['ref']}") for a in allowed_numbers(pf)]
    if sources is not None:
        n_sources = len(sources)
    src_claims = [extract_claims(t) for t in (sources or [])]

    p_issues, bad_sents, subject = period_issues(text, fact.get("period"))
    claims: list[Claim] = []
    for si, sent in enumerate(SENT_RE.split(text)):
        cs = extract_claims(sent)
        modes = [c.matched for c in cs]  # signed | abs (방향 표현 유무)
        cited = [int(n) for n in CITE_RE.findall(sent) if 1 <= int(n) <= len(src_claims)]
        pos, used = [], []
        for c in cs:  # 문장 안 숫자 위치 (비율을 먼저 뽑으므로 순서와 무관하게, 겹치지 않는 첫 위치)
            k = sent.find(c.text)
            while k >= 0 and any(a0 <= k < b0 for a0, b0 in used):
                k = sent.find(c.text, k + 1)
            pos.append(max(k, 0))
            if k >= 0:
                used.append((k, k + len(c.text)))
        # 기간 표현은 바로 뒤에 나오는 첫 숫자에만 붙인다 ('2분기 2,038억원에서 4,078억원으로'의 4,078억원은 당분기)
        bind: dict[int, str] = {}
        for end, lab in subject.get(si, []):
            after = sorted((cp, j) for j, cp in enumerate(pos) if cp >= end)
            if after:
                bind[after[0][1]] = lab
        for j, (c, mode0) in enumerate(zip(cs, modes)):
            want = bind.get(j, "cur")
            _match(c, allowed)
            if c.status == "unsupported" and c.kind == "amount" and LOWER_BOUND_RE.match(c.after):
                # 'N조 원 돌파/상회/이상' 은 실제 값이 N 이상(10% 이내)이면 맞는 표현
                for a in allowed:
                    if a["kind"] == "amount" and c.value <= a["value"] <= c.value * 1.1:
                        c.status, c.matched = "ok", a["ref"] + "(하한 표현)"
                        break
            if c.status == "unsupported" and cited:  # 인용한 원문에 같은 숫자가 있는지
                for n in cited:
                    if any(sc.kind == c.kind and abs(abs(sc.value) - abs(c.value)) <= c.tol for sc in src_claims[n - 1]):
                        c.status, c.matched = "ok", f"S{n} 원문"
                        break
            if si in bad_sents and c.status == "ok":
                c.status = "wrong_period"  # 숫자는 맞지만 다른 기간이라고 씀
            elif want != "cur" and c.status == "ok" and c.matched and not c.matched.startswith("S"):
                # 바로 앞 기간이 전분기·전년동기인 숫자만 본다. 당분기 뒤에 비교용 전기 숫자가 나오는 건 정상
                if ref_period(c.matched) != want:
                    # 예: '2분기 영업이익은 4,078억원' 인데 4,078억원은 3분기 값 → 같은 기간 값으로 다시 대조
                    same = [a for a in allowed if ref_period(a["ref"]) == want]
                    c.status, c.matched = "unsupported", mode0
                    _match(c, same)
                    if c.status != "ok":
                        c.status, c.matched = "wrong_period", f"{want}:{c.text}"
        claims += cs

    issues: list[str] = list(p_issues)
    for c in claims:
        if c.status == "unsupported":
            issues.append(f"팩트 테이블에 없는 숫자: '{c.text}'")
        elif c.status == "wrong_period" and c.matched and c.matched.split(":")[0] in PERIOD_NAME:
            issues.append(f"기간과 맞지 않는 숫자: '{c.text}' (앞에 쓴 기간은 {PERIOD_NAME[c.matched.split(':')[0]]}인데 숫자표의 {PERIOD_NAME[c.matched.split(':')[0]]} 값과 다름)")
        elif c.status == "wrong_sign":
            issues.append(f"방향(증가/감소)이 틀린 숫자: '{c.text}' (실제 {c.matched})")

    for m in PCT_RE.finditer(text):
        if m.group("sign") and _direction(text[m.end():]):
            issues.append(f"부호와 증감 표현 중복: '{text[m.start():m.end() + 4].strip()}' → 부호 없이 '{m.group('num')}{m.group('unit')} 감소/증가'처럼 쓴다")

    turns = {it.get("yoy_turn") for it in fact["metrics"].values()} | {it.get("qoq_turn") for it in fact["metrics"].values()}
    for pf in peer_facts or []:
        turns |= {it.get("yoy_turn") for it in pf["metrics"].values()} | {it.get("qoq_turn") for it in pf["metrics"].values()}
    for w in TURN_WORDS:
        if w in text and w not in turns:
            issues.append(f"팩트에 없는 상태 표현: '{w}'")

    for n in CITE_RE.findall(text):
        if not 1 <= int(n) <= n_sources:
            issues.append(f"존재하지 않는 근거 번호: [S{n}]")
    for sent in SENT_RE.split(text):
        if any(w in sent for w in CAUSE_WORDS) and not CITE_RE.search(sent):
            issues.append(f"근거 인용 없는 원인 서술: '{sent.strip()[:60]}'")
        m = SUPERLATIVE_RE.search(sent)
        if m and not CITE_RE.search(sent):
            issues.append(f"근거 없는 최상급 표현: '{m.group(0)}' ('{sent.strip()[:40]}')")

    n_ok = sum(c.status == "ok" for c in claims)
    return {
        "passed": not issues,
        "n_numbers": len(claims),
        "n_ok": n_ok,
        "n_bad": len(claims) - n_ok,
        "issues": issues,
        "claims": [asdict(c) for c in claims],
    }
