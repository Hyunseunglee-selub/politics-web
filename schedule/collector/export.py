"""수집기 정리본(data/events)을 화면이 읽는 최종 형식으로 내보냅니다.

최종 형식은 schedule/FORMAT.md에 정리되어 있습니다.

    data/schedule.json                    지금 일정: 14일 전부터 앞으로의 일정 전부
    data/schedule-archive/YYYY-MM.json    지난 일정: 한 달에 한 파일

정당 주요일정은 party.py가 받아둔 첨부파일(data/party/)에서 읽어 함께 넣습니다.

변경·취소·새 일정은 tracking.py가 지난번에 내보낸 파일과 비교해서 채웁니다.

관리자 수정(schedule/manual/edits.json)은 manual.py가 추적 전에 적용합니다.

세미나·기자회견의 related_committees는 members.py가 의원 정보로 채웁니다.

기념일은 anniversaries.py가 schedule/manual/anniversaries.json에서 만들어 추적 뒤에 넣습니다.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

from . import anniversaries as anniv, manual, members as member_info
from .tracking import align_ids, missing_types, track

# 같은 시각일 때 보여줄 종류 순서 (FORMAT.md "정렬")
TYPE_ORDER = ["본회의", "위원회", "국회의장", "국회부의장", "정당 주요일정", "기자회견", "세미나", "기념일"]

# 수집기 API → 최종 종류. 통합 API는 기자회견과 부의장만 씁니다 (나머지는 다른 API와 중복).
SOURCE_TYPES = {
    "plenary": ["본회의"],
    "committee": ["위원회"],
    "speaker": ["국회의장"],
    "seminar": ["세미나"],
    "all_schedule": ["기자회견", "국회부의장"],
    "political_schedule": ["정당 주요일정"],
}
_ALL_SCHEDULE_KINDS = {"기자회견": "기자회견", "의장단(부의장)": "국회부의장"}

CURRENT_PAST_DAYS = 14  # schedule.json에 담는 지난 일수
GENERIC_SPECIAL = "특별위원회"
BUDGET_COMMITTEE = "예산결산특별위원회"
_SPECIAL_IN_TITLE = re.compile(r"\(([^()]*특별위원회)\)")
_LEADING_NUMBER = re.compile(r"^\d+\.\s*")

FIELDS = [
    "id", "date", "start_time", "end_time", "time_text", "type", "subtype", "title",
    "committee", "special_committee", "agenda", "location", "host", "attendees", "url",
    "attachments", "related_committees", "status", "changes", "changed_at", "added_at", "origin",
]


def convert(event: dict) -> dict | None:
    """수집기 정리본 일정 1건을 최종 형식으로 바꿉니다. 내보내지 않는 일정이면 None."""
    type_ = _type_of(event)
    if type_ is None:
        return None
    extra = event.get("extra") or {}
    title = _fix(event.get("title"))
    location = _fix(event.get("location"))
    if type_ == "국회부의장" and not location and " / " in title:
        # 부의장 일정은 제목 끝에 " / 장소"가 붙어 옵니다.
        title, location = (part.strip() for part in title.rsplit(" / ", 1))
    committee, special = _committee_of(type_, _fix(event.get("committee")), title)

    out = {
        "id": event["id"],
        "date": event["date"],
        "start_time": event.get("start_time") or "",
        "end_time": event.get("end_time") or "",
        "time_text": _fix(event.get("time_text")),
        "type": type_,
        "subtype": _fix(extra.get("meeting_type")) if type_ == "위원회" else "",
        "title": title,
        "committee": committee,
        "special_committee": special,
        "agenda": agenda_lines(event.get("description")) if type_ in ("본회의", "위원회") else [],
        "location": location,
        "host": _fix(event.get("host")),
        "attendees": [],
        "url": event.get("url") or "",
        "attachments": [extra["image_url"]] if extra.get("image_url") else [],
        "related_committees": [],
        "status": "예정",
        "changes": [],
        "changed_at": "",
        "added_at": "",  # 처음 수집분은 "새 일정"으로 보지 않습니다.
        "origin": "자동",
    }
    assert list(out) == FIELDS
    return out


def agenda_lines(description: object) -> list[str]:
    """안건 글을 한 줄에 하나씩 나눕니다. 맨 앞 번호는 빼고, ※ 안내 문구는 버립니다."""
    lines = []
    for line in _fix(description, keep_newlines=True).split("\n"):
        line = line.strip()
        if not line or line.startswith("※"):
            continue
        line = _LEADING_NUMBER.sub("", line).strip()
        if line:
            lines.append(line)
    return lines


def sort_key(event: dict) -> tuple:
    return (
        event["date"],
        event["start_time"] == "",  # 시각이 없는 일정은 그날 맨 뒤
        event["start_time"],
        TYPE_ORDER.index(event["type"]),
        event["title"],
        event["id"],
    )


def build_events(events_dir: Path, extra_events: list[dict] | None = None) -> list[dict]:
    """정리본 전체 + 정당 일정 → 최종 형식 일정 목록 (추적 전)."""
    events, seen = [], set()
    for path in sorted(events_dir.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9].json")):
        for raw in json.loads(path.read_text(encoding="utf-8"))["events"]:
            event = convert(raw)
            if event is None or event["id"] in seen:
                continue
            seen.add(event["id"])
            events.append(event)
    for event in extra_events or []:
        if event["id"] not in seen:
            seen.add(event["id"])
            events.append(event)
    return events


def load_previous(out_dir: Path) -> list[dict]:
    """지난번에 내보낸 일정 전체 (schedule.json + 지난 일정 파일). 같은 id는 한 번만."""
    paths = [out_dir / "schedule.json"] + sorted((out_dir / "schedule-archive").glob("*.json"))
    events, seen = [], set()
    for path in paths:
        if not path.exists():
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        for e in doc.get("events", []) if isinstance(doc, dict) else []:
            # 이전 형식(가짜 데이터 등)은 비교 기준으로 쓰지 않습니다.
            if isinstance(e, dict) and list(e) == FIELDS and e["id"] not in seen:
                seen.add(e["id"])
                events.append(e)
    return events


def recheck_sources(events_dir: Path, out_dir: Path, today: date, extra_events: list[dict] | None = None,
                    manual_dir: Path | None = None) -> set[str]:
    """오늘 이후 일정이 사라진 API. 몇 분 뒤 이 API만 다시 받아 확인합니다 (5-4 결정)."""
    state = manual.load_state(manual_dir / "state.json") if manual_dir else {}
    previous = manual.revert_for_matching(load_previous(out_dir), state)
    hidden = manual.hidden_ids(state.get("last_valid") or {"edits": []})
    previous = [e for e in previous if e["id"] not in hidden and e.get("origin") != "직접"
                and e["type"] != anniv.TYPE]
    types = missing_types(previous, build_events(events_dir, extra_events), today)
    return {source for source, source_types in SOURCE_TYPES.items()
            if source != "political_schedule" and set(source_types) & types}


def export(events_dir: Path, status: dict, out_dir: Path, today: date, now: str,
           extra_events: list[dict] | None = None, manual_dir: Path | None = None,
           members: list[dict] | None = None, api_dates: dict | None = None,
           holidays: dict | None = None) -> dict:
    """정리본 전체를 읽어 최종 파일을 씁니다. 내용이 바뀐 파일만 다시 씁니다.

    extra_events: 이미 최종 형식인 일정 (정당 주요일정)
    manual_dir: schedule/manual 폴더 (관리자 수정). 없으면 관리자 수정을 적용하지 않습니다.
    members: 의원 정보 (members.py). 없으면 related_committees는 지난번 값을 그대로 둡니다.
    api_dates: 한국천문연구원 API로 받은 음력·절기 날짜 (kasi.py). 기념일 목록의 날짜 표보다 먼저 씁니다.
    holidays: 한국천문연구원 API로 받은 공휴일 {해: [{date, name}]} (kasi.py). 없으면 지난번 목록을 그대로 씁니다.
    """
    failed = failed_sources(status)
    previous = load_previous(out_dir)
    # 기념일은 추적하지 않고 매번 목록에서 새로 만듭니다.
    previous_anniv = [e for e in previous if e["type"] == anniv.TYPE]
    previous = [e for e in previous if e["type"] != anniv.TYPE]
    current = build_events(events_dir, extra_events)

    state, alerts, problems = {}, [], []
    edits = {"edits": [], "added": []}
    if manual_dir is not None:
        state = manual.load_state(manual_dir / "state.json")
        edits, problems = manual.load(manual_dir / "edits.json", state)
        alerts += manual.format_alert(problems, state)
    # 같은 일정 알아보기는 관리자 값을 국회 값으로 되돌린 지난번 파일로 합니다.
    reverted = manual.revert_for_matching(previous, state)
    current = align_ids(reverted, current)
    current_start = (today - timedelta(days=CURRENT_PAST_DAYS)).isoformat()
    member_info.fill(current, members or [], reverted, current_start)
    current, edit_alerts = manual.apply(current, edits, state)
    alerts += edit_alerts
    hidden = manual.hidden_ids(edits)
    current = [e for e in current if e["id"] not in hidden]
    previous = [e for e in previous if e["id"] not in hidden]

    events, tracked = track(previous, current, today, now, held_types={f["type"] for f in failed})
    if manual_dir is not None:
        anniv_events, anniv_alerts = _anniversaries(manual_dir, today, previous_anniv, state, api_dates)
        events += anniv_events
        alerts += anniv_alerts
    events.sort(key=sort_key)

    today_text = today.isoformat()

    written = []
    current = [e for e in events if e["date"] >= current_start]
    holiday_list = _holidays(holidays, out_dir / "schedule.json")
    if _write_if_changed(out_dir / "schedule.json", current, failed, now, holiday_list):
        written.append("schedule.json")

    months: dict[str, list[dict]] = {}
    for e in events:
        if e["date"] < today_text:
            months.setdefault(e["date"][:7], []).append(e)
    archive_dir = out_dir / "schedule-archive"
    for month, month_events in sorted(months.items()):
        if _write_if_changed(archive_dir / f"{month}.json", month_events, failed, now):
            written.append(f"schedule-archive/{month}.json")

    if manual_dir is not None:
        if manual.write_if_changed(manual_dir / "id-list.csv", manual.id_list_csv(current)):
            written.append("schedule/manual/id-list.csv")
        state_text = json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
        if manual.write_if_changed(manual_dir / "state.json", state_text):
            written.append("schedule/manual/state.json")

    return {"events": len(events), "current": len(current), "months": len(months), "written": written,
            "tracked": tracked, "alerts": alerts, "edit_problems": problems}


def failed_sources(status: dict) -> list[dict]:
    """마지막 실행에서 실패한 API를 최종 종류 기준으로 알려줍니다."""
    failed_ids = (status.get("last_run") or {}).get("failed_sources") or []
    result = []
    for source_id in failed_ids:
        last_success = ((status.get("sources") or {}).get(source_id) or {}).get("last_success") or ""
        for type_ in SOURCE_TYPES.get(source_id, []):
            result.append({"type": type_, "last_success": last_success})
    result.sort(key=lambda x: TYPE_ORDER.index(x["type"]))
    return result


# ---------------------------------------------------------------- 내부 도구


def _anniversaries(manual_dir: Path, today: date, previous: list[dict], state: dict,
                   api_dates: dict | None = None) -> tuple[list[dict], list[dict]]:
    """2026-01-01부터 내년 12월 31일까지의 기념일. 목록 파일이 깨졌으면 지난번 기념일을 그대로 씁니다.

    음력·절기 날짜는 API 값이 있으면 그것을, 없으면 목록 파일의 year_dates 표를 씁니다.
    """
    doc, problems = anniv.load(manual_dir / "anniversaries.json")
    if doc is None:
        return previous, anniv.format_alert(problems, state)
    table = {key: dict(years) for key, years in (doc.get("year_dates") or {}).items()}
    for key, years in (api_dates or {}).items():
        if key in table and isinstance(years, dict):
            table[key].update(years)
    doc = {**doc, "year_dates": table}
    events, problems = anniv.expand(doc, anniv.START, date(today.year + 1, 12, 31))
    return events, anniv.format_alert(problems, state)


def _holidays(holidays: dict | None, previous_path: Path) -> list[dict]:
    """공휴일(쉬는 날) 목록. 날짜순입니다. API 값이 없으면 지난번 schedule.json의 목록을 그대로 씁니다."""
    result = [{"date": h["date"], "name": h["name"]}
              for year in (holidays or {}).values() for h in (year or [])
              if isinstance(h, dict) and h.get("date") and h.get("name")]
    if not result:
        try:
            old = json.loads(previous_path.read_text(encoding="utf-8"))
            return list(old.get("holidays") or []) if isinstance(old, dict) else []
        except (OSError, json.JSONDecodeError):
            return []
    return sorted(result, key=lambda h: (h["date"], h["name"]))


def _type_of(event: dict) -> str | None:
    source = event.get("source")
    if source == "political_schedule":
        return None  # 공지 글 자체는 내보내지 않고, 첨부파일 내용은 party.py가 만듭니다.
    if source == "all_schedule":
        return _ALL_SCHEDULE_KINDS.get(event.get("kind"))
    types = SOURCE_TYPES.get(source)
    return types[0] if types else None


def _committee_of(type_: str, committee: str, title: str) -> tuple[str, str]:
    """(committee, special_committee). 한시적 특위는 "특별위원회"로 묶고 실제 이름을 따로 둡니다."""
    if type_ != "위원회":
        return "", ""
    in_title = [name.strip() for name in _SPECIAL_IN_TITLE.findall(title) if name.strip() != BUDGET_COMMITTEE]
    if in_title:
        # 기후위기특위처럼 다른 상임위 이름으로 등록된 경우가 있어 제목의 이름을 우선합니다.
        return GENERIC_SPECIAL, in_title[-1]
    if committee == GENERIC_SPECIAL:
        return GENERIC_SPECIAL, ""
    if committee.endswith("특별위원회") and committee != BUDGET_COMMITTEE:
        return GENERIC_SPECIAL, committee
    return committee, ""


def _fix(value: object, keep_newlines: bool = False) -> str:
    """국회 데이터에 깨져 들어오는 'middot;'을 '·'로 바꾸고 앞뒤 공백을 정리합니다."""
    if value is None:
        return ""
    text = str(value).replace("&middot;", "·").replace("middot;", "·")
    if keep_newlines:
        return text.strip()
    return " ".join(text.split())


def _write_if_changed(path: Path, events: list[dict], failed: list[dict], now: str,
                      holidays: list[dict] | None = None) -> bool:
    """일정, 실패 정보, 공휴일이 바뀌었을 때만 씁니다. updated_at은 내용이 바뀐 시각입니다.

    holidays가 None이면(지난 달 파일) 공휴일 항목을 넣지 않습니다.
    """
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            old = None
        if (isinstance(old, dict) and old.get("events") == events
                and old.get("failed_sources") == failed and old.get("holidays") == holidays
                and "updated_at" in old):
            return False
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {"updated_at": now, "failed_sources": failed}
    if holidays is not None:
        doc["holidays"] = holidays
    doc["events"] = events
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return True
