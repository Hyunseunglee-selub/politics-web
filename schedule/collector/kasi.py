"""한국천문연구원 공공데이터 API (공공데이터포털)를 부릅니다.

- 특일 정보(SpcdeInfoService): 공휴일, 국경일, 기념일, 24절기, 잡절
- 음양력 정보(LrsrCldInfoService): 음력 날짜 → 양력 날짜

인증키는 환경변수 HOLIDAY_API_KEY에서 읽습니다. 오류 메시지와 기록에 인증키와 요청 주소를 넣지 않습니다.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable

BASE_URL = "https://apis.data.go.kr/B090041/openapi/service"
SPECIAL_DAYS = "SpcdeInfoService"
LUNAR = "LrsrCldInfoService"
USER_AGENT = "Mozilla/5.0 (politics-web schedule)"


class KasiError(RuntimeError):
    """API 호출 실패. 메시지에 인증키와 주소를 넣지 않습니다."""


def _default_opener(url: str, timeout: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


class KasiClient:
    def __init__(self, api_key: str | None = None, *, timeout: float = 20, pause: float = 0.1,
                 opener: Callable[[str, float], bytes] = _default_opener,
                 sleep: Callable[[float], None] = time.sleep):
        self._key = api_key if api_key is not None else os.environ.get("HOLIDAY_API_KEY", "")
        if not self._key:
            raise KasiError("HOLIDAY_API_KEY가 비어 있습니다.")
        self._timeout = timeout
        self._pause = pause
        self._opener = opener
        self._sleep = sleep
        self.request_count = 0

    def items(self, service: str, operation: str, **params: object) -> list[dict]:
        """한 번 조회해서 item 목록을 돌려줍니다. 실패하면 KasiError."""
        query = {"serviceKey": self._key, "numOfRows": 100, "pageNo": 1, "_type": "json"}
        query.update(params)
        url = f"{BASE_URL}/{service}/{operation}?{urllib.parse.urlencode(query)}"
        last_error = ""
        for attempt in range(3):
            if attempt:
                self._sleep(3 * attempt)
            self.request_count += 1
            try:
                body = self._opener(url, self._timeout)
            except urllib.error.HTTPError as e:
                last_error = f"HTTP {e.code}"
                continue
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last_error = f"연결 실패 ({type(e).__name__})"
                continue
            finally:
                self._sleep(self._pause)
            return parse(body, operation)
        raise KasiError(f"{operation}: {last_error}")


def parse(body: bytes, operation: str = "") -> list[dict]:
    """JSON 또는 XML 응답 → item 목록. 오류 응답이면 KasiError (결과 코드와 메시지만)."""
    text = body.decode("utf-8", errors="replace").strip()
    if text.startswith("{"):
        doc = json.loads(text)
        response = doc.get("response") or {}
        header = response.get("header") or {}
        code = str(header.get("resultCode", ""))
        if code not in ("00", "0000"):
            raise KasiError(f"{operation}: {code} {header.get('resultMsg', '')}".strip())
        items = ((response.get("body") or {}).get("items") or {})
        item = items.get("item") if isinstance(items, dict) else None
        if item is None:
            return []
        return item if isinstance(item, list) else [item]
    # 인증키 오류 등은 _type=json이어도 XML로 옵니다.
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise KasiError(f"{operation}: 응답을 읽을 수 없습니다") from None
    code = root.findtext(".//resultCode") or root.findtext(".//returnReasonCode") or ""
    message = root.findtext(".//resultMsg") or root.findtext(".//returnAuthMsg") or root.findtext(".//errMsg") or ""
    if code not in ("00", "0000"):
        raise KasiError(f"{operation}: {code} {message}".strip())
    return [{child.tag: (child.text or "") for child in item} for item in root.iter("item")]


def locdate(item: dict) -> str:
    """특일 정보의 locdate(20260217) → "2026-02-17"."""
    text = str(item.get("locdate", ""))
    return f"{text[:4]}-{text[4:6]}-{text[6:8]}" if len(text) == 8 else ""


# ---------------------------------------------------------------- 하루 한 번 받아 두는 정보 (data/kasi.json)

_LUNAR_KEY = re.compile(r"^음력 (\d{1,2})월 (\d{1,2})일$")


def fetch_daily(client: KasiClient, path: Path, years: list[int], table_keys: list[str], today: str) -> dict:
    """공휴일과 기념일 날짜 표(year_dates)에 쓸 날짜를 받아 path에 저장합니다.

    오늘 이미 받았으면 다시 받지 않습니다. 일부가 실패하면 그 부분만 지난번 값을 씁니다.
    돌려주는 값: {"fetched": bool, "problems": [...]}
    """
    old = load(path)
    if old.get("fetched_on") == today and all(str(y) in old.get("holidays", {}) for y in years):
        return {"fetched": False, "problems": []}
    holidays = dict(old.get("holidays") or {})
    year_dates = {k: dict(v) for k, v in (old.get("year_dates") or {}).items()}
    problems = []
    other_keys = [k for k in table_keys if not _LUNAR_KEY.match(k)]
    for year in years:
        y = str(year)
        try:
            rows = []
            for month in range(1, 13):
                rows += client.items(SPECIAL_DAYS, "getRestDeInfo", solYear=year, solMonth=f"{month:02d}")
            holidays[y] = sorted(({"date": locdate(r), "name": str(r.get("dateName", "")).strip()}
                                  for r in rows if str(r.get("isHoliday", "Y")) == "Y" and locdate(r)),
                                 key=lambda h: (h["date"], h["name"]))
        except KasiError as e:
            problems.append(f"{year}년 공휴일: {e}")
        for key in table_keys:
            m = _LUNAR_KEY.match(key)
            if not m:
                continue
            try:
                items = client.items(LUNAR, "getSolCalInfo", lunYear=year,
                                     lunMonth=f"{int(m.group(1)):02d}", lunDay=f"{int(m.group(2)):02d}")
                plain = [i for i in items if str(i.get("lunLeapmonth", "평")) != "윤"]
                if plain:
                    i = plain[0]
                    year_dates.setdefault(key, {})[y] = (
                        f"{int(i['solYear']):04d}-{int(i['solMonth']):02d}-{int(i['solDay']):02d}")
            except (KasiError, KeyError, ValueError) as e:
                problems.append(f"{year}년 {key}: {e}")
        if other_keys:
            # 한식(잡절), 동지(24절기)처럼 이름으로 찾는 날
            try:
                found = {}
                for operation in ("getSundryDayInfo", "get24DivisionsInfo"):
                    for month in range(1, 13):
                        for r in client.items(SPECIAL_DAYS, operation, solYear=year, solMonth=f"{month:02d}"):
                            found.setdefault(str(r.get("dateName", "")).strip(), locdate(r))
                for key in other_keys:
                    if found.get(key):
                        year_dates.setdefault(key, {})[y] = found[key]
            except KasiError as e:
                problems.append(f"{year}년 잡절·절기: {e}")
    doc = {"fetched_on": today, "holidays": holidays, "year_dates": year_dates}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return {"fetched": True, "problems": problems}


def load(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return doc if isinstance(doc, dict) else {}
