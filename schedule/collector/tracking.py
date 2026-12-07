"""변경·취소·새 일정 추적 (FORMAT.md "변경·취소·새 일정").

지난번에 내보낸 파일(data/schedule.json + data/schedule-archive/)을 기준으로,
이번에 새로 만든 일정과 비교해서 status, changes, changed_at, added_at을 채웁니다.

1) 같은 일정 알아보기
   - id가 같으면 같은 일정 (본회의·위원회는 국회가 고유 번호를 줘서 id가 바뀌지 않음)
   - 세미나·기자회견·의장·부의장·정당 일정은 내용이 바뀌면 id가 바뀌므로:
     같은 종류 + 같은 날짜 + 같은 제목 → 같은 일정 (시각·장소만 바뀐 경우)
     같은 종류 + 같은 제목 + 같은 주최 + 앞뒤 14일 안 → 같은 일정 (날짜가 바뀐 경우)
     제목이 바뀌면 알아볼 수 없어 "취소 + 새 일정"이 됩니다.
   - 같은 일정으로 알아본 경우 지난번 id를 그대로 씁니다.
2) 변경: 날짜·시작·끝 시각·time_text·장소가 바뀌면 "변경"으로 기록
   (빈 값을 처음 채운 경우, 값이 비워진 경우는 제외. 시각이 바뀌면 time_text는 따로 기록하지 않음)
3) 취소: 오늘 이후 일정이 사라지면 "취소"로 남김. 단, 수집 실패한 종류, 한꺼번에 많이 사라진 종류,
   정당 주요일정은 판단하지 않고 지난번 내용을 그대로 둡니다.
4) 되살림: "취소"였던 일정이 다시 나타나면 원래 상태로 돌리고 기록을 남김
5) 새 일정: 지난번에 없던 일정은 added_at에 지금 시각
"""

from __future__ import annotations

import re
from datetime import date, timedelta

TRACKED_FIELDS = ["date", "start_time", "end_time", "time_text", "location"]
NO_CANCEL_TYPES = {"정당 주요일정"}  # 당일 파일 하나로만 들어오므로 취소 판단을 하지 않음
MOVE_WINDOW_DAYS = 14
MASS_DROP_RATIO = 0.3  # 한 종류의 앞으로 일정 중 이 비율보다 많이 사라지면 수집 오류로 봄
MASS_DROP_MIN = 5  # 단, 이 건수 이상 사라졌을 때만 (몇 건짜리 종류가 쉽게 걸리지 않게)


def track(previous: list[dict], current: list[dict], today: date, now: str,
          held_types: set[str] = frozenset()) -> tuple[list[dict], dict]:
    """(최종 일정 목록, 요약). previous가 비어 있으면(처음 실행) 추적하지 않고 그대로 돌려줍니다."""
    if not previous:
        return current, {"first_run": True}
    today_text = today.isoformat()
    pairs = _match(previous, current)  # 새 일정 id → 지난번 일정

    result, summary = [], {"changed": 0, "cancelled": 0, "restored": 0, "added": 0, "held": []}
    used_prev = set()
    for event in current:
        old = pairs.get(event["id"])
        if old is None:
            event = dict(event, added_at=now)
            summary["added"] += 1
            result.append(event)
            continue
        used_prev.add(old["id"])
        merged, kind = _carry_over(old, event, now)
        if kind:
            summary[kind] += 1
        result.append(merged)

    missing = [e for e in previous if e["id"] not in used_prev]
    held = _held_types(previous, missing, today_text, held_types)
    summary["held"] = sorted(held)
    for old in missing:
        if old.get("origin") == "직접":
            continue  # 관리자가 edits.json에서 지운 일정은 그냥 없앱니다.
        if (old["date"] < today_text or old["status"] == "취소" or old["type"] in NO_CANCEL_TYPES
                or old["type"] in held):
            result.append(old)  # 지난 일정, 이미 취소, 판단하지 않는 종류 → 지난번 그대로
            continue
        result.append(_cancel(old, now))
        summary["cancelled"] += 1

    # 같은 id가 두 번 나오지 않게 (지난번 id를 이어받은 일정과 겹치는 경우 대비)
    seen, unique = set(), []
    for e in result:
        if e["id"] not in seen:
            seen.add(e["id"])
            unique.append(e)
    return unique, summary


def align_ids(previous: list[dict], current: list[dict]) -> list[dict]:
    """같은 일정으로 알아본 새 일정에 지난번 id를 붙입니다 (관리자 수정을 id로 적용하기 전에 씀)."""
    if not previous:
        return current
    pairs = _match(previous, current)
    return [dict(e, id=pairs[e["id"]]["id"]) if e["id"] in pairs else e for e in current]


def missing_types(previous: list[dict], current: list[dict], today: date) -> set[str]:
    """이번 수집에서 오늘 이후 일정이 사라진 종류. 다시 확인(몇 분 뒤 재수집)이 필요한지 판단할 때 씁니다."""
    if not previous:
        return set()
    today_text = today.isoformat()
    pairs = _match(previous, current)
    used = {old["id"] for old in pairs.values()}
    return {e["type"] for e in previous
            if e["id"] not in used and e["date"] >= today_text and e["status"] != "취소"
            and e["type"] not in NO_CANCEL_TYPES}


# ---------------------------------------------------------------- 내부 도구


def _norm(text: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", text or "")


def _match(previous: list[dict], current: list[dict]) -> dict[str, dict]:
    """새 일정 id → 같은 일정으로 본 지난번 일정."""
    prev_by_id = {e["id"]: e for e in previous}
    pairs: dict[str, dict] = {}
    used: set[str] = set()
    rest = []
    for e in current:
        old = prev_by_id.get(e["id"])
        if old is not None and old["type"] == e["type"]:
            pairs[e["id"]] = old
            used.add(old["id"])
        else:
            rest.append(e)
    if not rest:
        return pairs

    current_ids = {e["id"] for e in current}
    # 지난번에 있었는데 이번에 id로 찾지 못한 일정만 짝 후보
    candidates = [e for e in previous if e["id"] not in used and e["id"] not in current_ids]

    # 1단계: 같은 종류 + 같은 날짜 + 같은 제목 (시각이 가까운 것부터)
    by_day: dict[tuple, list[dict]] = {}
    for old in candidates:
        by_day.setdefault((old["type"], old["date"], _norm(old["title"])), []).append(old)
    still = []
    for e in rest:
        group = [o for o in by_day.get((e["type"], e["date"], _norm(e["title"])), []) if o["id"] not in used]
        if group:
            old = min(group, key=lambda o: _minutes_apart(o["start_time"], e["start_time"]))
            pairs[e["id"]] = old
            used.add(old["id"])
        else:
            still.append(e)

    # 2단계: 날짜가 바뀐 경우. 같은 종류 + 같은 제목 + 같은 주최 + 앞뒤 14일 안 (가까운 날짜부터)
    for e in still:
        group = [o for o in candidates
                 if o["id"] not in used and o["type"] == e["type"] and _norm(o["title"]) == _norm(e["title"])
                 and o.get("host", "") == e.get("host", "") and _days_apart(o["date"], e["date"]) <= MOVE_WINDOW_DAYS]
        if group:
            old = min(group, key=lambda o: _days_apart(o["date"], e["date"]))
            pairs[e["id"]] = old
            used.add(old["id"])
    return pairs


def _carry_over(old: dict, new: dict, now: str) -> tuple[dict, str | None]:
    """지난번 일정의 추적 정보를 이어받고, 바뀐 항목을 기록합니다. (일정, "changed"/"restored"/None)"""
    merged = dict(new)
    merged["id"] = old["id"]
    merged["added_at"] = old.get("added_at", "")
    changes = list(old.get("changes") or [])
    status = old.get("status") or "예정"
    changed_at = old.get("changed_at") or ""
    kind = None

    if new.get("status") == "취소":
        # 관리자가 edits.json에서 "취소"로 고친 일정 (자동 수집 일정은 항상 "예정"으로 들어옴)
        if status != "취소":
            changes.append({"field": "status", "before": status, "after": "취소", "at": now})
            status, changed_at, kind = "취소", now, "cancelled"
    elif status == "취소":
        status = "변경" if any(c["field"] != "status" for c in changes) else "예정"
        changes.append({"field": "status", "before": "취소", "after": status, "at": now})
        changed_at, kind = now, "restored"

    real_change = False
    time_changed = any(old.get(f, "") != new.get(f, "") and old.get(f, "") and new.get(f, "")
                       for f in ("start_time", "end_time"))
    for field in TRACKED_FIELDS:
        before, after = old.get(field, ""), new.get(field, "")
        # 같거나, 빈 값을 처음 채웠거나, 값이 비워진 경우는 "변경"으로 보지 않음
        if before == after or before == "" or after == "":
            continue
        if field == "time_text" and time_changed:  # 시각이 바뀌면 같은 내용이므로 한 번만 기록
            continue
        changes.append({"field": field, "before": before, "after": after, "at": now})
        real_change = True
    if real_change:
        status = "취소" if status == "취소" else "변경"
        changed_at = now
        kind = kind or "changed"

    merged.update(status=status, changes=changes, changed_at=changed_at)
    return merged, kind


def _cancel(old: dict, now: str) -> dict:
    changes = list(old.get("changes") or [])
    changes.append({"field": "status", "before": old.get("status") or "예정", "after": "취소", "at": now})
    return dict(old, status="취소", changes=changes, changed_at=now)


def _held_types(previous: list[dict], missing: list[dict], today_text: str, held: set[str]) -> set[str]:
    """취소 판단을 미룰 종류: 수집 실패한 종류 + 한꺼번에 많이 사라진 종류."""
    result = set(held)
    future_total: dict[str, int] = {}
    future_missing: dict[str, int] = {}
    for e in previous:
        if e["date"] >= today_text and e["status"] != "취소":
            future_total[e["type"]] = future_total.get(e["type"], 0) + 1
    for e in missing:
        if e["date"] >= today_text and e["status"] != "취소":
            future_missing[e["type"]] = future_missing.get(e["type"], 0) + 1
    for type_, count in future_missing.items():
        if count >= MASS_DROP_MIN and count > future_total.get(type_, 0) * MASS_DROP_RATIO:
            result.add(type_)
    return result


def _minutes_apart(a: str, b: str) -> int:
    if not a or not b:
        return 0 if a == b else 24 * 60
    return abs((int(a[:2]) * 60 + int(a[3:5])) - (int(b[:2]) * 60 + int(b[3:5])))


def _days_apart(a: str, b: str) -> int:
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)
