"""국회 Open API 호출을 담당합니다.

- 한 페이지 조회(get_page)와 모든 페이지 조회(get_all)를 제공합니다.
- 일시적인 오류(연결 끊김, 서버 오류)는 몇 번 다시 시도합니다.
- 오류 메시지에 인증키가 들어가지 않도록 주의합니다.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

BASE_URL = "https://open.assembly.go.kr/portal/openapi"
USER_AGENT = "Mozilla/5.0 (assembly-schedule-collector)"
MAX_PAGE_SIZE = 1000

# 이 코드가 오면 잠시 뒤 다시 시도해 볼 만합니다(국회 서버 쪽 일시 오류).
RETRYABLE_API_CODES = {"ERROR-500", "ERROR-600"}
RETRYABLE_HTTP_CODES = {408, 429, 500, 502, 503, 504}


class AssemblyApiError(RuntimeError):
    """국회 API 호출 실패. 메시지에 인증키를 넣지 않습니다."""


class _Retryable(Exception):
    pass


def _default_opener(url: str, timeout: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


class AssemblyClient:
    def __init__(
        self,
        api_key: str,
        *,
        timeout: float = 30,
        retry_waits: tuple[float, ...] = (3, 10),
        pause: float = 0.2,
        opener: Callable[[str, float], bytes] = _default_opener,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not api_key:
            raise AssemblyApiError("국회 API 인증키가 비어 있습니다.")
        self._api_key = api_key
        self._timeout = timeout
        self._retry_waits = retry_waits  # 재시도 사이 대기 시간(초). 개수 = 재시도 횟수
        self._pause = pause  # 요청 사이 쉬는 시간(초). 국회 서버에 부담을 덜 주기 위함
        self._opener = opener
        self._sleep = sleep
        self.request_count = 0

    def get_page(self, code: str, params: dict, page: int = 1, size: int = MAX_PAGE_SIZE) -> tuple[int, list[dict]]:
        """한 페이지를 조회해 (전체 건수, 이번 페이지 행 목록)을 돌려줍니다."""
        if not 1 <= size <= MAX_PAGE_SIZE:
            raise ValueError(f"size는 1~{MAX_PAGE_SIZE} 사이여야 합니다.")
        query = {"KEY": self._api_key, "Type": "json", "pIndex": page, "pSize": size, **params}
        url = f"{BASE_URL}/{code}?{urllib.parse.urlencode(query)}"
        where = f"{code} {_describe(params)} 페이지 {page}"

        attempts = len(self._retry_waits) + 1
        for attempt in range(attempts):
            try:
                return self._request_once(code, url, where)
            except _Retryable as error:
                if attempt == attempts - 1:
                    raise AssemblyApiError(f"{where}: {error} (재시도 {attempts - 1}회 후 실패)") from None
                self._sleep(self._retry_waits[attempt])
        raise AssertionError("unreachable")

    def _request_once(self, code: str, url: str, where: str) -> tuple[int, list[dict]]:
        if self.request_count:
            self._sleep(self._pause)
        self.request_count += 1
        try:
            body = self._opener(url, self._timeout)
        except urllib.error.HTTPError as error:
            if error.code in RETRYABLE_HTTP_CODES:
                raise _Retryable(f"HTTP {error.code}") from None
            raise AssemblyApiError(f"{where}: HTTP {error.code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as error:
            # URLError 안의 상세 내용에는 주소(인증키 포함)가 들어갈 수 있어 종류만 남깁니다.
            raise _Retryable(f"연결 오류({type(error).__name__})") from None

        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise _Retryable("JSON이 아닌 응답") from None
        return parse_payload(code, payload, where)


def parse_payload(code: str, payload: object, where: str = "") -> tuple[int, list[dict]]:
    """국회 API 응답에서 (전체 건수, 행 목록)을 꺼냅니다."""
    if not isinstance(payload, dict):
        raise AssemblyApiError(f"{where}: 응답 구조가 예상과 다릅니다.")

    # 데이터가 없거나 오류일 때는 최상위에 RESULT만 옵니다.
    if "RESULT" in payload:
        result_code = _result_code(payload["RESULT"])
        if result_code == "INFO-200":
            return 0, []
        if result_code in RETRYABLE_API_CODES:
            raise _Retryable(result_code)
        raise AssemblyApiError(f"{where}: 국회 API 오류 {result_code}")

    try:
        head = payload[code][0]["head"]
        total = int(head[0]["list_total_count"])
        result_code = _result_code(head[1]["RESULT"])
        rows = payload[code][1].get("row", []) if len(payload[code]) > 1 else []
    except (KeyError, IndexError, TypeError, ValueError):
        raise AssemblyApiError(f"{where}: 응답 구조가 예상과 다릅니다.") from None

    if result_code != "INFO-000":
        raise AssemblyApiError(f"{where}: 국회 API 오류 {result_code}")
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise AssemblyApiError(f"{where}: 행 목록 형식이 예상과 다릅니다.")
    return total, rows


def get_all(client: AssemblyClient, code: str, params: dict, size: int = MAX_PAGE_SIZE) -> list[dict]:
    """모든 페이지를 차례로 받아 합칩니다. 받은 건수가 전체 건수와 다르면 실패로 봅니다."""
    rows: list[dict] = []
    page = 1
    expected = None
    while True:
        total, page_rows = client.get_page(code, params, page=page, size=size)
        if expected is None:
            expected = total
        elif total != expected:
            raise AssemblyApiError(f"{code} {_describe(params)}: 조회 중 전체 건수가 바뀌었습니다({expected}→{total}).")
        rows.extend(page_rows)
        if len(rows) >= expected:
            break
        if not page_rows:
            raise AssemblyApiError(f"{code} {_describe(params)}: {expected}건 중 {len(rows)}건만 받았습니다.")
        page += 1
    if len(rows) != expected:
        raise AssemblyApiError(f"{code} {_describe(params)}: 전체 {expected}건인데 {len(rows)}건을 받았습니다.")
    return rows


def _result_code(result: object) -> str:
    code = result.get("CODE") if isinstance(result, dict) else None
    return code if isinstance(code, str) else "UNKNOWN"


def _describe(params: dict) -> str:
    return ",".join(f"{k}={v}" for k, v in params.items()) or "조건없음"
