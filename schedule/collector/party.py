"""정당 주요일정: 국회 "주요정치일정" 공지의 첨부 엑셀 파일을 받아 읽습니다.

공보담당관실이 매일 올리는 공지에 그날의 정당별 일정 엑셀(.xlsx)이 붙어 옵니다.
여기서 국민의힘·더불어민주당의 당대표·원내대표 일정만 골라 일정으로 만듭니다.
(권한대행·직무대행 포함. 본회의·위원회 회의는 이미 따로 있으므로 뺍니다.)

    data/party/YYYY-MM-DD.xlsx   받아둔 첨부파일 (한 번 받은 날은 다시 받지 않음)

엑셀 모양 (2025-12 ~ 2026-12 파일 6개로 확인)
    B1  【11월 16일 월요일】주요정치일정
    B3  국민의힘 (02-...)          C3  더불어민주당 (02-...)
    B4  정당 일정 페이지 주소       C4  ...
    B5  【장동혁 당대표】           C5  【김민석 당대표】
    B6  09:00 현장 최고위원회의 / 청와대 사랑채 분수대 앞
    ...
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import urllib.request
import zipfile
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree

from .textutil import clean_line, parse_date

PARTIES = ["국민의힘", "더불어민주당"]
ROLES = ["당대표", "원내대표"]  # "당대표 권한대행", "원내대표 직무대행"도 포함

# 첨부파일은 브라우저처럼 요청하고 게시판 주소를 Referer로 보내야 받을 수 있습니다 (없으면 HTTP 400).
_BOARD_URL = "https://www.assembly.go.kr/portal/bbs/B0000052/list.do?menuNo=600144"
_BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
_ALLOWED_PREFIX = "https://www.assembly.go.kr/"
_MAX_BYTES = 2_000_000  # 보통 15KB 안팎. 이보다 크면 엑셀이 아닌 것으로 봅니다.

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_CELL_REF = re.compile(r"^([A-Z]+)(\d+)$")
_TITLE_DATE = re.compile(r"【\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일")
_PERSON = re.compile(r"^【\s*(.+?)\s*】$")
_TIMED = re.compile(r"^([01]?\d|2[0-3])\s*:\s*([0-5]\d)\s*(.*)$")
_LIVE_MARK = re.compile(r"\s*\(L\)\s*$")  # 민주당 일정 끝의 (L). 뜻이 확인되지 않아 뺍니다.
_NO_EVENT = re.compile(r"일정\s*없음|^통\s*상\s*업\s*무$")
# 시각 대신 "계속, 본회의", "(지속) 본회의", "직후, ○○대회"처럼 오는 줄의 앞말
_RELATIVE = re.compile(r"^\(?\s*(계속|지속|직후|이어서|오전|오후)\s*\)?\s*,?\s*")
# 이미 본회의·위원회 일정으로 들어 있는 국회 회의 (최고위원회의, 당 특별위원회 발대식 등은 남김)
_ASSEMBLY_MEETING = re.compile(r"^(\(미정\)\s*)?본회의(\s|\(|$)|위원회\s*(전체회의|.*소위원회)$|^국정감사")


# ---------------------------------------------------------------- 받기


def attachment_urls(raw_rows: list[dict]) -> dict[str, str]:
    """주요정치일정 공지 원본 행들 → {공지 날짜: 첨부파일 주소}."""
    result = {}
    for row in raw_rows:
        day = parse_date(row.get("WRITE_DATE"))
        url = clean_line(row.get("ATTACH_FILE_URL"))
        if day and url.startswith(_ALLOWED_PREFIX):
            result[day] = url
    return result


def download_missing(urls: dict[str, str], folder: Path, opener=None) -> dict:
    """아직 받지 않은 날의 첨부파일만 받습니다. {"downloaded": [...], "failed": [...]}"""
    opener = opener or _download
    folder.mkdir(parents=True, exist_ok=True)
    downloaded, failed = [], []
    for day, url in sorted(urls.items()):
        path = folder / f"{day}.xlsx"
        if path.exists():
            continue
        try:
            body = opener(url)
            if not body.startswith(b"PK"):
                raise ValueError("엑셀 파일이 아님")
            parse_xlsx(body)  # 읽을 수 있는지 먼저 확인
        except Exception as error:  # 하루 실패가 나머지를 막지 않게 합니다.
            failed.append({"date": day, "error": f"{type(error).__name__}: {error}"})
            continue
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(body)
        tmp.replace(path)
        downloaded.append(day)
    return {"downloaded": downloaded, "failed": failed}


def _download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": _BROWSER_UA, "Referer": _BOARD_URL})
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read(_MAX_BYTES + 1)
    if len(body) > _MAX_BYTES:
        raise ValueError("파일이 너무 큼")
    return body


# ---------------------------------------------------------------- 읽기


def parse_xlsx(body: bytes) -> dict:
    """엑셀 → {"month_day": (월, 일) 또는 None, "cells": {(열, 행): 글}}"""
    with zipfile.ZipFile(BytesIO(body)) as book:
        names = set(book.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = ElementTree.fromstring(book.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")))
        sheet = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))[0]
        root = ElementTree.fromstring(book.read(sheet))
    cells = {}
    for c in root.iter(f"{{{_NS['m']}}}c"):
        match = _CELL_REF.match(c.get("r", ""))
        if not match:
            continue
        kind = c.get("t")
        if kind == "s":
            v = c.find("m:v", _NS)
            text = shared[int(v.text)] if v is not None and v.text else ""
        elif kind == "inlineStr":
            text = "".join(t.text or "" for t in c.iter(f"{{{_NS['m']}}}t"))
        else:
            v = c.find("m:v", _NS)
            text = v.text if v is not None and v.text else ""
        if text.strip():
            cells[(match[1], int(match[2]))] = text
    title = " ".join(text for (col, row), text in cells.items() if row <= 2)
    found = _TITLE_DATE.search(title)
    return {"month_day": (int(found[1]), int(found[2])) if found else None, "cells": cells}


def party_events(body: bytes, notice_date: str, leaders: dict | None = None) -> list[dict]:
    """첨부파일 1개 → 최종 형식 일정 목록 (export.py의 FIELDS 순서).

    leaders: {정당: {"당대표": 이름, "원내대표": 이름}}. 선거 기간처럼 당대표가 "상임선거대책위원장" 등 다른 직함으로
    적힌 날에도 이름으로 알아보기 위해 씁니다. 이 파일에서 찾은 당대표·원내대표 이름이 여기에 더해집니다.
    """
    leaders = leaders if leaders is not None else {}
    sheet = parse_xlsx(body)
    day = _event_date(sheet["month_day"], notice_date)
    cells = sheet["cells"]
    merged: dict[tuple, dict] = {}

    for party, column, header_row in _party_columns(cells):
        known = leaders.setdefault(party, {})
        homepage = ""
        role = None
        for row in sorted(r for (c, r) in cells if c == column and r > header_row):
            lines = [x for x in (_clean(x) for x in cells[(column, row)].split("\n")) if x]
            if not lines:
                continue
            first = lines[0]
            if first.startswith("http"):
                homepage = homepage or first
                continue
            person = _PERSON.match(first)
            if person:
                role = _role_of(person[1])
                name = person[1].split()[0] if person[1].split() else ""
                if role:
                    # 직책마다 지금 맡은 사람 한 명만 기억합니다 (사람이 바뀌면 덮어씀).
                    for base in ROLES:
                        if base in role.split():
                            known[base] = name
                else:
                    role = next((base for base, holder in known.items() if holder == name), None)
                continue
            if role is None or _NO_EVENT.search(first):
                continue
            event = _parse_line(first)
            if event is None:
                continue
            for extra in lines[1:]:  # 한 칸 안의 둘째 줄부터: (장소), ※ 안내
                if extra.startswith("※"):
                    continue
                if not event["location"]:
                    event["location"] = extra[1:-1].strip() if extra.startswith("(") and extra.endswith(")") else extra
            if _ASSEMBLY_MEETING.search(event["title"]):
                continue
            key = (party, event["start_time"], _norm(event["title"]))
            if key in merged:
                if role not in merged[key]["attendees"]:
                    merged[key]["attendees"].append(role)
                merged[key]["location"] = merged[key]["location"] or event["location"]
                continue
            merged[key] = _make_event(day, party, event, role, homepage)

    for e in merged.values():
        e["attendees"].sort(key=lambda r: (0 if r.startswith("당대표") else 1, r))
    return list(merged.values())


def load_all(folder: Path) -> list[dict]:
    """받아둔 첨부파일 전체를 날짜순으로 읽어 일정 목록으로 만듭니다. 읽지 못한 파일은 건너뜁니다."""
    events, leaders = [], {}
    for path in sorted(folder.glob("????-??-??.xlsx")):
        try:
            events.extend(party_events(path.read_bytes(), path.stem, leaders))
        except (zipfile.BadZipFile, ElementTree.ParseError, KeyError, IndexError, ValueError):
            continue
    return events


# ---------------------------------------------------------------- 내부 도구


def _party_columns(cells: dict) -> list[tuple[str, str, int]]:
    """(정당, 열, 정당 이름이 있는 행). 두 당의 열 위치를 머리글에서 찾습니다."""
    found = {}
    for (col, row), text in sorted(cells.items(), key=lambda x: (x[0][1], x[0][0])):
        head = _clean(text)
        for party in PARTIES:
            if party not in found and head.startswith(party):
                found[party] = (party, col, row)
    return [found[p] for p in PARTIES if p in found]


def _role_of(person: str) -> str | None:
    """'장동혁 당대표' → '당대표', '홍길동 원내대표 직무대행' → '원내대표 직무대행', 그 밖은 None."""
    parts = person.split()
    for i, part in enumerate(parts):
        if part in ROLES:
            return " ".join(parts[i:])
    return None


def _parse_line(line: str) -> dict | None:
    timed = _TIMED.match(line)
    relative = ""
    if timed:
        start, rest = f"{int(timed[1]):02d}:{timed[2]}", timed[3].strip()
    else:
        start, rest = "", line
        found = _RELATIVE.match(rest)
        if found:
            relative, rest = found[1], rest[found.end():].strip()
    rest = _LIVE_MARK.sub("", rest)
    if " / " in rest:
        title, location = (x.strip() for x in rest.split(" / ", 1))
    elif "/" in rest:
        title, location = (x.strip() for x in rest.rsplit("/", 1))
    else:
        title, location = rest, ""
    title, location = _LIVE_MARK.sub("", title), _LIVE_MARK.sub("", location)
    if not title:
        return None
    return {"start_time": start, "time_text": start or relative, "title": title, "location": location}


def _event_date(month_day: tuple[int, int] | None, notice_date: str) -> str:
    """엑셀 제목의 월·일을 쓰고, 연도는 공지 날짜에서 가져옵니다 (12월/1월 경계 보정)."""
    if not month_day:
        return notice_date
    year = int(notice_date[:4])
    month, day = month_day
    notice_month = int(notice_date[5:7])
    if month == 12 and notice_month == 1:
        year -= 1
    elif month == 1 and notice_month == 12:
        year += 1
    return parse_date(f"{year:04d}-{month:02d}-{day:02d}") or notice_date


def _clean(text: str) -> str:
    """공백 정리. 행사 이름에 <...>가 자주 들어가므로 HTML 태그로 보고 지우지 않습니다."""
    return " ".join(html.unescape(text).replace("middot;", "·").split())


def _norm(text: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", text)


def _make_event(day: str, party: str, event: dict, role: str, homepage: str) -> dict:
    basis = json.dumps(["party", day, party, event["start_time"], _norm(event["title"])], ensure_ascii=False)
    return {
        "id": hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16],
        "date": day,
        "start_time": event["start_time"],
        "end_time": "",
        "time_text": event["time_text"],
        "type": "정당 주요일정",
        "subtype": party,
        "title": event["title"],
        "committee": "",
        "special_committee": "",
        "agenda": [],
        "location": event["location"],
        "host": party,
        "attendees": [role],
        "url": homepage if homepage.startswith(("http://", "https://")) else "",
        "attachments": [],
        "related_committees": [],
        "status": "예정",
        "changes": [],
        "changed_at": "",
        "added_at": "",
        "origin": "자동",
    }
