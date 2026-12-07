"""API마다 다른 원본 행을 하나의 공통 형식(일정 1건)으로 바꿉니다.

공통 형식은 docs/data-format.md에 정리되어 있습니다.
수집기는 무엇을 보여줄지 정하지 않으므로, 원본에 있는 정보는 가능한 한 모두 옮깁니다.
"""

from __future__ import annotations

import hashlib
import json
from typing import Callable
from urllib.parse import parse_qs, urlparse

from .sources import SOURCES_BY_ID
from .textutil import clean_line, clean_text, parse_date, parse_time


def normalize(source_id: str, row: dict) -> dict:
    """원본 행 1개를 공통 형식으로 바꿉니다. 날짜를 해석할 수 없으면 ValueError."""
    source = SOURCES_BY_ID[source_id]
    day = parse_date(row.get(source.date_field))
    if day is None:
        raise ValueError(f"{source_id}: 날짜를 해석할 수 없습니다({row.get(source.date_field)!r})")

    fields = _NORMALIZERS[source_id](row)
    time_text = clean_line(fields.pop("time_text", ""))
    start, end = parse_time(time_text)
    ref = fields.pop("ref", None)

    event = {
        "id": _make_id(source_id, ref, row),
        "source": source_id,
        "source_name": source.name,
        "kind": fields.pop("kind"),
        "date": day,
        "start_time": start,
        "end_time": end,
        "time_text": time_text,
        "title": fields.pop("title"),
        "committee": fields.pop("committee", ""),
        "location": fields.pop("location", ""),
        "host": fields.pop("host", ""),
        "description": fields.pop("description", ""),
        "url": _safe_url(fields.pop("url", "")),
        "ref": ref,
        "extra": {k: v for k, v in fields.items() if v not in (None, "", [])},
    }
    return event


def _make_id(source_id: str, ref: str | None, row: dict) -> str:
    # 고유 번호가 있으면 그걸로, 없으면 원본 내용 전체로 만듭니다.
    # 고유 번호가 없는 일정은 내용이 바뀌면 id도 바뀝니다.
    basis = ref or json.dumps(row, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(f"{source_id}|{basis}".encode("utf-8")).hexdigest()[:16]


def _safe_url(value: object) -> str:
    text = clean_line(value)
    return text if urlparse(text).scheme in ("http", "https") else ""


def _query_value(url: object, key: str) -> tuple[str, str] | None:
    """링크 주소에서 고유 번호를 꺼냅니다. (호스트, 값) 또는 None."""
    parsed = urlparse(clean_line(url))
    values = parse_qs(parsed.query).get(key, [])
    if len(values) == 1 and values[0].strip():
        return parsed.hostname or "", values[0].strip()
    return None


# ---------------------------------------------------------------- API별 정리 함수


def _plenary(row: dict) -> dict:
    found = _query_value(row.get("LINK_URL"), "uniqId")
    return {
        "kind": "본회의",
        "title": clean_line(row.get("TITLE")),
        "time_text": row.get("MEETTING_TIME"),
        "description": clean_text(row.get("CONTS")),
        "url": row.get("LINK_URL"),
        "ref": f"plenary:{found[1]}" if found else None,
        "session": clean_line(row.get("MEETINGSESSION")),
        "degree": clean_line(row.get("CHA")),
        "unit": clean_line(row.get("UNIT_NM")),
    }


# 위원회 상세 링크의 cmtCnclDivCd 값 → 회의 구분 (2026-12-03 실제 데이터로 확인)
COMMITTEE_MEETING_TYPES = {
    "001": "전체회의",
    "002": "소위원회",
    "004": "공청회",
    "008": "국정조사",
    "999": "기타",
}


def _committee(row: dict) -> dict:
    found = _query_value(row.get("LINK_URL2"), "cmtSchSn")
    type_code = _query_value(row.get("LINK_URL2"), "cmtCnclDivCd")
    type_code = type_code[1] if type_code else ""
    return {
        "kind": "위원회",
        "title": clean_line(row.get("TITLE")),
        "committee": clean_line(row.get("COMMITTEE_NAME")),
        "time_text": row.get("MEETING_TIME"),
        "description": clean_text(row.get("ANGUN")),
        "url": row.get("LINK_URL2"),
        "ref": f"committee:{found[0]}:{found[1]}" if found else None,
        # 처음 보는 코드는 비워 두고 meeting_type_code에 원래 코드를 남깁니다.
        "meeting_type": COMMITTEE_MEETING_TYPES.get(type_code, ""),
        "meeting_type_code": type_code,
        "session": clean_line(row.get("SESS")),
        "degree": clean_line(row.get("DEGREE")),
        "committee_code": clean_line(row.get("HR_DEPT_CD")),
        "unit": clean_line(row.get("UNIT_NM")),
    }


def _speaker(row: dict) -> dict:
    # 내용 끝에 " / 장소"가 붙어 옵니다. 예: "경찰청장 예방 / 의장집무실"
    contents = clean_line(row.get("CONTENTS"))
    title, location = contents, ""
    if " / " in contents:
        title, location = (part.strip() for part in contents.rsplit(" / ", 1))
    return {
        "kind": "의장단(국회의장)",
        "title": title,
        "location": location,
        "time_text": row.get("SCHEDULETIME"),
        "contents": contents,
    }


def _seminar(row: dict) -> dict:
    return {
        "kind": "세미나",
        "title": clean_line(row.get("TITLE")),
        "time_text": row.get("STIME"),
        "location": clean_line(row.get("LOCATION")),
        "host": clean_line(row.get("NAME")),
        "description": clean_text(row.get("DESCRIPTION")),
        "url": row.get("LINK"),
        "image_url": _safe_url(row.get("IMGLINK")),
        "phone": clean_line(row.get("PHONE")),
    }


def _notice(kind: str) -> Callable[[dict], dict]:
    # 의사일정공지와 주요정치일정은 게시판 공지글입니다. 실제 일정은 첨부파일에 있습니다.
    def convert(row: dict) -> dict:
        attachments = [u for u in (_safe_url(row.get("ATTACH_FILE_URL")), _safe_url(row.get("PDF_FILE_URL"))) if u]
        return {
            "kind": kind,
            "title": clean_line(row.get("NOTICE_TITLE")),
            "host": clean_line(row.get("DEPT_NAME")),
            "description": clean_text(row.get("CONTENT")),
            "attachments": attachments,
            "notice_type": clean_line(row.get("NOTICE_NM")),
        }
    return convert


def _all_schedule(row: dict) -> dict:
    return {
        "kind": clean_line(row.get("SCH_KIND")) or "기타",
        "title": clean_line(row.get("SCH_CN")),
        "time_text": row.get("SCH_TM"),
        "committee": clean_line(row.get("CMIT_NM")),
        "location": clean_line(row.get("EV_PLC")),
        "host": clean_line(row.get("EV_INST_NM")),
        "meeting_type": clean_line(row.get("CONF_DIV")),
        "session": clean_line(row.get("CONF_SESS")),
        "degree": clean_line(row.get("CONF_DGR")),
    }


_NORMALIZERS: dict[str, Callable[[dict], dict]] = {
    "plenary": _plenary,
    "committee": _committee,
    "speaker": _speaker,
    "seminar": _seminar,
    "agenda_notice": _notice("의사일정공지"),
    "political_schedule": _notice("주요정치일정"),
    "all_schedule": _all_schedule,
}

assert set(_NORMALIZERS) == set(SOURCES_BY_ID), "sources.py와 normalize.py의 API 목록이 다릅니다."
