"""DART OpenAPI 클라이언트 (응답은 data/raw 에 캐시)."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from xml.etree import ElementTree as ET

import requests

from .config import DART_API_KEY, RAW

BASE = "https://opendart.fss.or.kr/api"

# 보고서 코드: 1분기 / 반기 / 3분기 / 사업보고서
REPRT = {1: "11013", 2: "11012", 3: "11014", 4: "11011"}


class DartError(RuntimeError):
    pass


def _key() -> str:
    if not DART_API_KEY:
        raise DartError(".env 에 DART_API_KEY 가 없습니다.")
    return DART_API_KEY


def _cache_path(endpoint: str, params: dict, ext: str):
    h = hashlib.md5(json.dumps(params, sort_keys=True).encode()).hexdigest()[:12]
    return RAW / f"{endpoint.replace('.', '_')}_{h}.{ext}"


def get_json(endpoint: str, **params) -> dict:
    path = _cache_path(endpoint, params, "json")
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    r = requests.get(f"{BASE}/{endpoint}", params={"crtfc_key": _key(), **params}, timeout=30)
    r.raise_for_status()
    data = r.json()
    status = data.get("status")
    if status not in ("000", "013"):  # 013 = 조회된 데이터 없음
        raise DartError(f"{endpoint} {status}: {data.get('message')}")
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def get_zip(endpoint: str, **params) -> bytes:
    path = _cache_path(endpoint, params, "zip")
    if path.exists():
        return path.read_bytes()
    r = requests.get(f"{BASE}/{endpoint}", params={"crtfc_key": _key(), **params}, timeout=120)
    r.raise_for_status()
    if not r.content.startswith(b"PK"):
        raise DartError(f"{endpoint}: zip 이 아닌 응답 {r.content[:200]!r}")
    path.write_bytes(r.content)
    return r.content


def corp_codes() -> dict[str, dict]:
    """상장사 이름 → {corp_code, stock_code}."""
    data = get_zip("corpCode.xml")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ET.fromstring(z.read(z.namelist()[0]))
    out: dict[str, dict] = {}
    for el in root.iter("list"):
        stock = (el.findtext("stock_code") or "").strip()
        if not stock:
            continue
        name = el.findtext("corp_name").strip()
        out[name] = {"corp_code": el.findtext("corp_code"), "stock_code": stock, "corp_name": name}
    return out


def company(corp_code: str) -> dict:
    return get_json("company.json", corp_code=corp_code)


def key_accounts(corp_code: str, year: int, quarter: int) -> list[dict]:
    """주요 재무계정 (단일회사)."""
    d = get_json("fnlttSinglAcnt.json", corp_code=corp_code, bsns_year=str(year), reprt_code=REPRT[quarter])
    return d.get("list", [])


def filings(corp_code: str, bgn: str, end: str, kind: str = "A") -> list[dict]:
    """정기공시 목록 (kind A = 정기공시)."""
    d = get_json("list.json", corp_code=corp_code, bgn_de=bgn, end_de=end, pblntf_ty=kind, page_count="100")
    return d.get("list", [])


def document(rcept_no: str) -> dict[str, bytes]:
    """공시 원문 zip → {파일명: xml bytes}."""
    data = get_zip("document.xml", rcept_no=rcept_no)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n) for n in z.namelist()}
