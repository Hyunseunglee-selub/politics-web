"""날짜, 시간, 글자 정리에 쓰는 작은 도구들."""

from __future__ import annotations

import html
import re
from datetime import date

_DATE_PATTERNS = [
    re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$"),  # 2026-12-03
    re.compile(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})\.?$"),  # 2007.01.12
    re.compile(r"^(\d{4})(\d{2})(\d{2})$"),  # 20261203
]
_TIME = re.compile(r"^\s*([01]?\d|2[0-3])\s*:\s*([0-5]\d)(?:\s*[~～\-–]\s*([01]?\d|2[0-4])\s*:\s*([0-5]\d))?\s*$")


def parse_date(value: object) -> str | None:
    """여러 형식의 날짜를 YYYY-MM-DD로 바꿉니다. 해석할 수 없으면 None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    for pattern in _DATE_PATTERNS:
        match = pattern.match(text)
        if match:
            try:
                return date(int(match[1]), int(match[2]), int(match[3])).isoformat()
            except ValueError:
                return None
    return None


def parse_time(value: object) -> tuple[str | None, str | None]:
    """'14:00' 또는 '14:00~17:00'을 (시작, 종료)로 바꿉니다.

    '본회의 산회 직후'처럼 시각이 아닌 글은 (None, None)을 돌려줍니다.
    원문은 따로 time_text에 보관하므로 정보가 사라지지 않습니다.
    """
    if not isinstance(value, str):
        return None, None
    match = _TIME.match(value)
    if not match:
        return None, None
    start = f"{int(match[1]):02d}:{match[2]}"
    end = f"{int(match[3]):02d}:{match[4]}" if match[3] else None
    return start, end


def clean_text(value: object) -> str:
    """HTML 태그와 특수문자 코드를 없애고 읽을 수 있는 글로 만듭니다.

    공지 API는 HTML이 두 번 이스케이프되어(&amp;lt;p&amp;gt;) 오기 때문에 여러 번 풀어줍니다.
    """
    if value is None:
        return ""
    text = str(value)
    for _ in range(3):
        unescaped = html.unescape(text)
        if unescaped == text:
            break
        text = unescaped
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)  # 한글 편집기 내부 데이터 등
    text = re.sub(r"<\s*(br|/p|/div|/li|/tr)\b[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def clean_line(value: object) -> str:
    """clean_text 결과를 한 줄로 합칩니다(제목, 장소 등)."""
    return " ".join(clean_text(value).split())
