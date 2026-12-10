"""기념일 목록(schedule/manual/anniversaries.json)을 날짜별 일정으로 펼칩니다.

목록의 날짜 규칙은 사람이 읽는 글 그대로 적습니다.

    "3월 1일"                              해마다 같은 날
    "3월 넷째 금요일", "3월 마지막 토요일"   몇째 주 무슨 요일
    "2월 마지막 날"                         그달의 마지막 날
    "10월 20일 (5년마다: 2030년, 2035년 …)"  몇 년에 한 번 (적힌 해부터 N년 간격)
    "음력 5월 5일 (단오)", "동지", "한식"   해마다 날짜가 바뀌는 날. year_dates 표에 적힌 양력 날짜를 씁니다

괄호 안의 다른 설명은 계산에 쓰지 않습니다. year_dates 표에 그해 날짜가 없으면 그해만 빼고 알립니다.
기념일은 국회 일정이 아니므로 변경·취소 추적과 관리자 수정(edits.json)을 거치지 않습니다.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import re
from datetime import date
from pathlib import Path

TYPE = "기념일"
START = date(2026, 1, 1)  # 이 날부터 만듭니다 (노동절·12·3 국민 주권의 날 등 새 기념일 때문)

_ORDINALS = {"첫째": 1, "둘째": 2, "셋째": 3, "넷째": 4, "다섯째": 5}
_WEEKDAYS = {"월": 0, "화": 1, "수": 2, "목": 3, "금": 4, "토": 5, "일": 6}
_FIXED = re.compile(r"^(\d{1,2})월 (\d{1,2})일$")
_NTH = re.compile(r"^(\d{1,2})월 (첫째|둘째|셋째|넷째|다섯째|마지막) ([월화수목금토일])요일$")
_LAST_DAY = re.compile(r"^(\d{1,2})월 마지막 날$")
_EVERY = re.compile(r"^(\d+)년마다:\s*(\d{4})년")
_NOTE = re.compile(r"\s*\(([^()]*)\)\s*$")


def load(path: Path) -> tuple[dict | None, list[str]]:
    """목록 파일을 읽습니다. 파일이 깨졌으면 (None, [문제])."""
    if not path.exists():
        return {"year_dates": {}, "anniversaries": []}, []
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        return None, [f"JSON 형식이 틀렸습니다 ({e.lineno}번째 줄)"]
    if not isinstance(doc, dict) or not isinstance(doc.get("anniversaries"), list):
        return None, ['"anniversaries" 목록이 없습니다']
    return doc, []


def expand(doc: dict, first: date, last: date) -> tuple[list[dict], list[str]]:
    """first~last 사이의 기념일 일정 목록과 문제 목록."""
    table = doc.get("year_dates") or {}
    events, problems = [], []
    for n, item in enumerate(doc.get("anniversaries") or [], start=1):
        if not isinstance(item, dict) or not str(item.get("title") or "").strip():
            problems.append(f"{n}번째 항목: title이 없습니다")
            continue
        title = " ".join(str(item["title"]).split())
        rule = " ".join(str(item.get("rule") or "").split())
        missing: list[int] = []
        try:
            days = dates_of(rule, first.year, last.year, table, missing)
        except ValueError as e:
            problems.append(f"{title}: {e}")
            continue
        if missing:
            problems.append(f'{title}: year_dates 표에 {", ".join(map(str, missing))}년 날짜가 없어 그해는 뺐습니다')
        for day in days:
            if first <= day <= last:
                events.append(event(day, title, str(item.get("category") or "").strip()))
    return events, problems


def dates_of(rule: str, first_year: int, last_year: int, table: dict, missing: list[int] | None = None) -> list[date]:
    """날짜 규칙 → 해당 연도들의 날짜. 규칙을 읽을 수 없으면 ValueError.

    year_dates 표를 쓰는 규칙인데 그해 날짜가 없으면 그해는 건너뛰고 missing에 적습니다.
    """
    every = None
    note = _NOTE.search(rule)
    if note:
        rule_main = rule[:note.start()].strip()
        m = _EVERY.match(note.group(1).strip())
        if m:
            every = (int(m.group(1)), int(m.group(2)))
    else:
        rule_main = rule
    out = []
    for year in range(first_year, last_year + 1):
        if every and (year - every[1]) % every[0]:
            continue
        if rule_main in table:
            text = (table.get(rule_main) or {}).get(str(year))
            if not text:
                if missing is not None:
                    missing.append(year)
                continue
            try:
                day = date.fromisoformat(text)
            except ValueError:
                raise ValueError(f'year_dates 표의 날짜 형식이 틀렸습니다: "{text}"') from None
        else:
            day = _date_in(rule_main, year)
        if day is not None:
            out.append(day)
    return out


def event(day: date, title: str, category: str) -> dict:
    key = hashlib.sha1(title.encode("utf-8")).hexdigest()[:8]
    return {
        "id": f"anniv-{day.isoformat()}-{key}",
        "date": day.isoformat(),
        "start_time": "",
        "end_time": "",
        "time_text": "",
        "type": TYPE,
        "subtype": category,
        "title": title,
        "committee": "",
        "special_committee": "",
        "agenda": [],
        "location": "",
        "host": "",
        "attendees": [],
        "url": "",
        "attachments": [],
        "related_committees": [],
        "status": "예정",
        "changes": [],
        "changed_at": "",
        "added_at": "",
        "origin": "자동",
    }


def format_alert(problems: list[str], state: dict) -> list[dict]:
    """목록 파일 문제 알림 (같은 문제는 한 번만)."""
    if not problems:
        return []
    key = "anniversaries|" + hashlib.sha1("\n".join(problems).encode("utf-8")).hexdigest()[:12]
    alerted = state.setdefault("alerted", {})
    if key in alerted:
        return []
    alerted[key] = True
    body = ("schedule/manual/anniversaries.json 에 고쳐야 할 부분이 있습니다.\n"
            "문제가 있는 항목은 빼고 나머지 기념일만 넣었습니다. 파일 전체가 깨진 경우에는 지난번 기념일을 그대로 둡니다.\n\n"
            + "\n".join(f"- {p}" for p in problems[:20]))
    return [{"title": "[확인 필요] 기념일 목록 오류", "body": body}]


def _date_in(rule: str, year: int) -> date | None:
    try:
        if m := _FIXED.match(rule):
            return date(year, int(m.group(1)), int(m.group(2)))
        if m := _LAST_DAY.match(rule):
            month = int(m.group(1))
            return date(year, month, calendar.monthrange(year, month)[1])
        if m := _NTH.match(rule):
            return _nth_weekday(year, int(m.group(1)), m.group(2), _WEEKDAYS[m.group(3)])
    except ValueError:
        raise ValueError(f'날짜가 없는 규칙입니다: "{rule}"') from None
    raise ValueError(f'날짜 규칙을 읽을 수 없습니다: "{rule}"')


def _nth_weekday(year: int, month: int, ordinal: str, weekday: int) -> date | None:
    days = [d for d in range(1, calendar.monthrange(year, month)[1] + 1)
            if date(year, month, d).weekday() == weekday]
    if ordinal == "마지막":
        return date(year, month, days[-1])
    n = _ORDINALS[ordinal]
    return date(year, month, days[n - 1]) if n <= len(days) else None
