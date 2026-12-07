"""API 하나를 조회합니다.

결과에는 받은 행과 함께 "어느 날짜부터 확실히 조회했는지(cover)"가 담깁니다.
cover는 (시작일, None) 모양이며, None은 "마지막 일정까지 제한 없이"라는 뜻입니다.
저장 단계에서는 시작일 이후의 기존 데이터만 새 데이터로 바꾸고, 그 전은 건드리지 않습니다.
그래서 지나간 일정은 계속 쌓이고, 국회가 최근 1년치만 주는 API도 예전 데이터가 지워지지 않습니다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .client import MAX_PAGE_SIZE, AssemblyApiError, AssemblyClient, get_all
from .sources import Source
from .textutil import parse_date


@dataclass
class FetchResult:
    source: Source
    rows: list[dict]  # cover 범위 안의 행
    cover: tuple[str, None] | None  # (시작일, None). None이면 바꿀 범위 없음
    dropped: int = 0  # 날짜를 해석할 수 없어서 뺀 행 수


def fetch_source(client: AssemblyClient, source: Source, start: date) -> FetchResult:
    """start 날짜 이후의 일정을 미래 끝까지 모두 받습니다."""
    if source.mode == "full":
        return _fetch_full(client, source, start.isoformat())
    if source.mode == "newest_first":
        return _fetch_newest_first(client, source, start.isoformat())
    raise ValueError(f"알 수 없는 조회 방식: {source.mode}")


def _fetch_full(client: AssemblyClient, source: Source, start: str) -> FetchResult:
    rows = get_all(client, source.code, dict(source.params))
    dated = [(parse_date(r.get(source.date_field)), r) for r in rows]
    dropped = sum(1 for d, _ in dated if d is None)
    days = [d for d, _ in dated if d]
    if not days:
        return FetchResult(source, [], None, dropped)
    # API가 제공하는 가장 오래된 날짜보다 앞은 "조회했다"고 볼 수 없으므로 범위에서 뺍니다.
    cover_start = max(start, min(days))
    kept = [r for d, r in dated if d and d >= cover_start]
    return FetchResult(source, kept, (cover_start, None), dropped)


def _fetch_newest_first(client: AssemblyClient, source: Source, start: str,
                        size: int = MAX_PAGE_SIZE) -> FetchResult:
    """최신 일정부터 페이지를 넘기다가 start보다 오래된 일정이 나오면 멈춥니다.

    국회 API가 날짜 내림차순으로 준다는 전제가 깨지면(순서가 뒤섞이면) 실패로 처리해
    기존 데이터를 지킵니다. 2026-12-03에 세미나·통합 API 각 3,000건으로 순서를 확인했습니다.
    """
    kept, dropped = [], 0
    previous = None  # 직전 행의 날짜
    expected = None  # 첫 페이지의 전체 건수
    received = 0
    page = 1
    while True:
        total, rows = client.get_page(source.code, dict(source.params), page=page, size=size)
        if expected is None:
            expected = total
        elif total != expected:
            # 조회 도중 일정이 추가·삭제되면 페이지 경계에서 행이 빠지거나 겹칠 수 있습니다.
            raise AssemblyApiError(f"{source.code}: 조회 중 전체 건수가 바뀌었습니다({expected}→{total}). 다음 실행에서 다시 받습니다.")
        received += len(rows)

        reached_older = False
        for row in rows:
            d = parse_date(row.get(source.date_field))
            if d is None:
                dropped += 1
                continue
            if previous is not None and d > previous:
                raise AssemblyApiError(f"{source.code}: 날짜 순서가 예상과 다릅니다({previous} 다음에 {d}).")
            previous = d
            if d >= start:
                kept.append(row)
            else:
                reached_older = True

        if reached_older or received >= expected:
            break
        if not rows:
            raise AssemblyApiError(f"{source.code}: 전체 {expected}건 중 {received}건만 받았습니다.")
        page += 1
    return FetchResult(source, kept, (start, None), dropped)
