"""관리자 직접 추가·수정·숨기기 (FORMAT.md "관리자 직접 추가·수정·숨기기", 7단계 결정).

    schedule/manual/edits.json    관리자가 GitHub 웹에서 고치는 파일
    schedule/manual/state.json    자동 갱신이 관리하는 기록 (사람이 고치지 않음)
                                  - last_valid: 마지막으로 형식이 맞았던 edits.json
                                  - baseline:   관리자가 고친 항목의 "고칠 당시 국회 값"
                                  - alerted:    이미 알린 내용 (같은 알림을 반복하지 않게)
    schedule/manual/id-list.csv   일정 id 찾기용 목록 (자동으로 만듦)

국회 값과 부딪힐 때 (7-2 결정 (라))
    고칠 당시의 국회 값을 기억해 두고, 국회 값이 그대로면 관리자 값을 씁니다.
    국회가 그 항목을 새로 바꾸면 국회 값을 쓰고 알립니다 (관리자 값과 같아졌으면 알리지 않음).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path

from .textutil import parse_date

TYPES = ["본회의", "위원회", "국회의장", "국회부의장", "정당 주요일정", "기자회견", "세미나"]
TEXT_FIELDS = ["date", "start_time", "end_time", "time_text", "type", "subtype", "title", "committee",
               "special_committee", "location", "host", "url"]
LIST_FIELDS = ["agenda", "attendees", "attachments", "related_committees"]
EDITABLE = set(TEXT_FIELDS) | set(LIST_FIELDS) | {"status"}
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


# ---------------------------------------------------------------- 읽기와 검사


def validate(doc: object) -> list[str]:
    """edits.json 내용 검사. 문제 목록 (비어 있으면 통과)."""
    if not isinstance(doc, dict):
        return ["파일 전체가 { } 로 감싸져 있어야 합니다."]
    problems = []
    unknown = set(doc) - {"edits", "added"}
    if unknown:
        problems.append(f"알 수 없는 항목: {', '.join(sorted(unknown))} (edits, added만 쓸 수 있습니다)")
    edits, added = doc.get("edits", []), doc.get("added", [])
    if not isinstance(edits, list):
        problems.append('"edits"는 [ ] 목록이어야 합니다.')
        edits = []
    if not isinstance(added, list):
        problems.append('"added"는 [ ] 목록이어야 합니다.')
        added = []

    for i, item in enumerate(edits, 1):
        where = f"edits {i}번째"
        if not isinstance(item, dict):
            problems.append(f"{where}: {{ }} 묶음이어야 합니다.")
            continue
        if not isinstance(item.get("id"), str) or not item["id"].strip():
            problems.append(f'{where}: "id"가 없습니다.')
        extra = set(item) - {"id", "set", "hide", "memo"}
        if extra:
            problems.append(f"{where}: 알 수 없는 항목 {', '.join(sorted(extra))}")
        if "hide" in item and item["hide"] is not True:
            problems.append(f'{where}: "hide"는 true만 쓸 수 있습니다.')
        values = item.get("set", {})
        if not isinstance(values, dict):
            problems.append(f'{where}: "set"은 {{ }} 묶음이어야 합니다.')
            continue
        if not values and item.get("hide") is not True:
            problems.append(f'{where}: "set" 또는 "hide"가 있어야 합니다.')
        problems.extend(f"{where}: {p}" for p in _check_values(values, editing=True))

    keys = set()
    for i, item in enumerate(added, 1):
        where = f"added {i}번째"
        if not isinstance(item, dict):
            problems.append(f"{where}: {{ }} 묶음이어야 합니다.")
            continue
        key = item.get("key")
        if not isinstance(key, str) or not key.strip():
            problems.append(f'{where}: "key"가 없습니다.')
        elif key in keys:
            problems.append(f'{where}: "key" {key}가 겹칩니다.')
        else:
            keys.add(key)
        for need in ("date", "type", "title"):
            if not item.get(need):
                problems.append(f'{where}: "{need}"가 없습니다.')
        values = {k: v for k, v in item.items() if k not in ("key", "memo")}
        problems.extend(f"{where}: {p}" for p in _check_values(values, editing=False))
    return problems


def _check_values(values: dict, editing: bool) -> list[str]:
    problems = []
    for field, value in values.items():
        if field not in EDITABLE or (field == "status" and not editing):
            problems.append(f'"{field}"는 고칠 수 없는 항목입니다.')
            continue
        if field in LIST_FIELDS:
            if not (isinstance(value, list) and all(isinstance(x, str) for x in value)):
                problems.append(f'"{field}"는 ["글자", ...] 목록이어야 합니다.')
            continue
        if not isinstance(value, str):
            problems.append(f'"{field}"는 "글자"여야 합니다.')
            continue
        if field == "date" and parse_date(value) != value:
            problems.append(f'"date"는 "2026-12-10" 같은 형식이어야 합니다.')
        if field in ("start_time", "end_time") and value and not _TIME.match(value):
            problems.append(f'"{field}"는 "14:00" 같은 형식이어야 합니다.')
        if field == "type" and value not in TYPES:
            problems.append(f'"type"은 {", ".join(TYPES)} 중 하나여야 합니다.')
        if field == "status" and value != "취소":
            problems.append('"status"는 "취소"만 쓸 수 있습니다.')
    return problems


def load(edits_path: Path, state: dict) -> tuple[dict, list[str]]:
    """(적용할 edits, 문제 목록). 형식이 틀리면 마지막으로 맞았던 내용을 씁니다."""
    empty = {"edits": [], "added": []}
    if not edits_path.exists():
        return empty, []
    text = edits_path.read_text(encoding="utf-8")
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as error:
        problems = [f"JSON 형식 오류: {error.lineno}번째 줄 {error.colno}번째 글자 근처 ({error.msg})"]
        return state.get("last_valid") or empty, problems
    problems = validate(doc)
    if problems:
        return state.get("last_valid") or empty, problems
    doc = {"edits": doc.get("edits", []), "added": doc.get("added", [])}
    state["last_valid"] = doc
    return doc, []


# ---------------------------------------------------------------- 적용


def hidden_ids(edits: dict) -> set[str]:
    return {item["id"] for item in edits["edits"] if item.get("hide") is True}


def revert_for_matching(previous: list[dict], state: dict) -> list[dict]:
    """지난번 파일에 들어 있는 관리자 값을 고칠 당시의 국회 값으로 되돌린 사본 (같은 일정 알아보기용)."""
    baseline = state.get("baseline", {})
    result = []
    for e in previous:
        fields = baseline.get(e["id"])
        if fields:
            e = dict(e)
            for field, info in fields.items():
                e[field] = info["assembly"]
        result.append(e)
    return result


def apply(current: list[dict], edits: dict, state: dict) -> tuple[list[dict], list[dict]]:
    """(관리자 수정·추가를 적용한 일정 목록, 알림 목록). state의 baseline·alerted를 고칩니다."""
    baseline = state.setdefault("baseline", {})
    alerted = state.setdefault("alerted", {})
    alerts = []
    by_id = {e["id"]: e for e in current}
    seen_edits = set()

    for item in edits["edits"]:
        event = by_id.get(item["id"])
        values = item.get("set") or {}
        if event is None or not values:
            continue
        seen_edits.add(item["id"])
        event_base = baseline.setdefault(item["id"], {})
        updated = dict(event)
        for field, admin_value in values.items():
            assembly_now = event.get(field, "" if field not in LIST_FIELDS else [])
            info = event_base.get(field)
            if info is None or info.get("admin") != admin_value:
                # 새로 고쳤거나 관리자가 값을 바꾼 경우: 지금의 국회 값을 기준으로 기억
                event_base[field] = {"admin": admin_value, "assembly": assembly_now}
                updated[field] = admin_value
            elif assembly_now == info["assembly"]:
                updated[field] = admin_value  # 국회 값이 그대로 → 관리자 값 유지
            else:
                updated[field] = assembly_now  # 국회가 새로 바꿈 → 국회 값을 따름
                key = f"{item['id']}|{field}|{json.dumps(assembly_now, ensure_ascii=False)}"
                if assembly_now != admin_value and key not in alerted:
                    alerted[key] = True
                    alerts.append({
                        "title": f"[확인 필요] 관리자가 고친 {field}를 국회가 바꿨습니다: {event.get('title', '')[:40]}",
                        "body": (f"일정 id: `{item['id']}` ({event.get('date', '')} {event.get('type', '')})\n\n"
                                 f"- 항목: `{field}`\n- 관리자 값: {_show(admin_value)}\n"
                                 f"- 고칠 당시 국회 값: {_show(info['assembly'])}\n- 지금 국회 값: {_show(assembly_now)}\n\n"
                                 "국회 값을 적용했습니다. 확인 후 schedule/manual/edits.json 에서 이 수정을 지우거나 고쳐 주세요."),
                    })
        by_id[item["id"]] = updated

    # 지워진 수정의 기억은 정리합니다 (다시 고치면 그때 국회 값으로 새로 기억).
    for event_id in list(baseline):
        if event_id not in seen_edits and event_id in by_id:
            del baseline[event_id]

    result = [by_id[e["id"]] for e in current]
    result.extend(_added_event(item) for item in edits["added"])
    return result, alerts


def format_alert(problems: list[str], state: dict) -> list[dict]:
    """edits.json 형식 오류 알림 (같은 오류는 한 번만)."""
    if not problems:
        return []
    key = "format|" + hashlib.sha1("\n".join(problems).encode("utf-8")).hexdigest()[:12]
    alerted = state.setdefault("alerted", {})
    if key in alerted:
        return []
    alerted[key] = True
    body = ("schedule/manual/edits.json 에 고쳐야 할 부분이 있어 이번 내용은 반영하지 않았습니다.\n"
            "마지막으로 형식이 맞았던 내용을 그대로 쓰고 있습니다.\n\n" + "\n".join(f"- {p}" for p in problems[:20]))
    return [{"title": "[확인 필요] edits.json 형식 오류", "body": body}]


def id_list_csv(events: list[dict]) -> str:
    """날짜, 시각, 종류, 제목, id 표 (관리자가 id를 찾을 때 씀)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["날짜", "시각", "종류", "제목", "id"])
    for e in events:
        writer.writerow([e["date"], e["start_time"] or e["time_text"], e["type"], e["title"], e["id"]])
    return out.getvalue()


def load_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def write_if_changed(path: Path, text: str) -> bool:
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return True


# ---------------------------------------------------------------- 내부 도구


def _added_event(item: dict) -> dict:
    from .export import FIELDS
    event = {f: ([] if f in LIST_FIELDS + ["changes"] else "") for f in FIELDS}
    event.update({k: v for k, v in item.items() if k in EDITABLE and k != "status"})
    event["id"] = "manual-" + hashlib.sha1(item["key"].encode("utf-8")).hexdigest()[:10]
    if not event["time_text"]:
        event["time_text"] = (f"{event['start_time']}~{event['end_time']}" if event["start_time"] and event["end_time"]
                              else event["start_time"])
    event.update(status="예정", origin="직접")
    return event


def _show(value: object) -> str:
    if value in ("", []):
        return "(비어 있음)"
    return ", ".join(value) if isinstance(value, list) else str(value)
