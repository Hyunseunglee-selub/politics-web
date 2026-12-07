"""수집한 데이터를 파일로 저장합니다.

data/
  raw/{API id}/{YYYY-MM}.json   국회 API 원본 행 (손대지 않은 그대로, 월별)
  events/{YYYY-MM}.json         공통 형식으로 정리한 일정 (화면이 읽는 파일, 월별)
  events/index.json             어떤 달에 몇 건이 있는지
  status.json                   API별 마지막 성공·실패 기록

events는 언제든 raw에서 다시 만들 수 있습니다(`python -m collector rebuild`).
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .normalize import normalize
from .sources import SOURCES, Source
from .textutil import parse_date


KST = ZoneInfo("Asia/Seoul")


class SuspiciousEmptyResult(RuntimeError):
    """기존에 일정이 있던 긴 기간이 갑자기 0건으로 오면 저장하지 않습니다."""


# 이 일수 이상인 범위가 통째로 비어 오면 국회 쪽 일시 오류로 보고 기존 데이터를 지킵니다.
SUSPICIOUS_EMPTY_DAYS = 7


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)

    # ------------------------------------------------------------ 원본(raw)

    def raw_path(self, source_id: str, month: str) -> Path:
        return self.root / "raw" / source_id / f"{month}.json"

    def load_raw(self, source_id: str, month: str) -> list[dict]:
        data = _read_json(self.raw_path(source_id, month))
        return data["rows"] if data else []

    def replace_range(self, source: Source, cover: tuple[str, str | None], rows: list[dict]) -> dict:
        """cover 범위(시작일~종료일) 안의 기존 행을 rows로 바꿉니다. 범위 밖은 그대로 둡니다.

        종료일이 None이면 "마지막 일정까지"입니다. 저장된 일정과 새 일정 중 가장 늦은 날짜까지로 봅니다.
        그래야 국회 API에서 사라진 먼 미래 일정도 파일에서 빠집니다.
        """
        start, end = cover
        if end is None:
            latest = [d for d in (parse_date(r.get(source.date_field)) for r in rows) if d]
            latest.append(self._latest_stored_date(source))
            end = max([start] + [d for d in latest if d])
        months = _months_in(start, end)
        by_month: dict[str, list[dict]] = {m: [] for m in months}
        for row in rows:
            d = parse_date(row.get(source.date_field))
            if d is None or not start <= d <= end:
                raise ValueError(f"{source.id}: 범위 밖의 행이 저장 단계로 들어왔습니다.")
            by_month[d[:7]].append(row)

        existing_in_range = 0
        current: dict[str, list[dict]] = {}
        for month in months:
            current[month] = self.load_raw(source.id, month)
            existing_in_range += sum(1 for r in current[month] if _in_range(r, source, start, end))

        span = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
        if not rows and existing_in_range and span >= SUSPICIOUS_EMPTY_DAYS:
            raise SuspiciousEmptyResult(
                f"{source.id}: {start}~{end} 기간에 기존 {existing_in_range}건이 있었는데 0건이 와서 저장하지 않았습니다.")

        changed = []
        for month in months:
            kept = [r for r in current[month] if not _in_range(r, source, start, end)]
            merged = sorted(kept + by_month[month], key=lambda r: _sort_key(r, source))
            if merged != current[month]:
                changed.append(month)
                path = self.raw_path(source.id, month)
                if merged:
                    _write_json(path, {"source": source.id, "source_name": source.name,
                                       "month": month, "count": len(merged), "rows": merged})
                elif path.exists():
                    path.unlink()
        return {"before": existing_in_range, "after": len(rows), "changed_months": changed, "end": end}

    def _latest_stored_date(self, source: Source) -> str | None:
        files = sorted((self.root / "raw" / source.id).glob("*.json"))
        if not files:
            return None
        dates = [parse_date(r.get(source.date_field)) for r in self.load_raw(source.id, files[-1].stem)]
        return max((d for d in dates if d), default=None)

    def raw_months(self) -> set[str]:
        return {p.stem for p in (self.root / "raw").glob("*/*.json")}

    # ------------------------------------------------------------ 정리본(events)

    def rebuild_events(self, months: set[str] | None = None) -> dict:
        """raw에서 events를 다시 만듭니다. months가 없으면 전체."""
        months = self.raw_months() if months is None else set(months)
        problems = 0
        events_dir = self.root / "events"
        for month in sorted(months):
            events, seen = [], set()
            for source in SOURCES:
                for row in self.load_raw(source.id, month):
                    try:
                        event = normalize(source.id, row)
                    except ValueError:
                        problems += 1
                        continue
                    if event["id"] in seen:  # 원본에 완전히 같은 행이 두 번 있는 경우
                        continue
                    seen.add(event["id"])
                    events.append(event)
            events.sort(key=lambda e: (e["date"], e["start_time"] or "99:99", e["source"], e["title"]))
            path = events_dir / f"{month}.json"
            if events:
                _write_json(path, {"month": month, "count": len(events), "events": events})
            elif path.exists():
                path.unlink()
        self._write_index()
        return {"months": len(months), "problems": problems}

    def _write_index(self) -> None:
        events_dir = self.root / "events"
        months = {}
        for path in sorted(events_dir.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9].json")):
            months[path.stem] = _read_json(path)["count"]
        _write_json(events_dir / "index.json", {
            "updated_at": _now(),
            "months": months,
            "sources": {s.id: s.name for s in SOURCES},
        })

    # ------------------------------------------------------------ 실행 기록

    def update_status(self, run: dict, per_source: dict[str, dict]) -> None:
        path = self.root / "status.json"
        status = _read_json(path) or {"sources": {}}
        status["last_run"] = run
        for source_id, info in per_source.items():
            entry = status["sources"].setdefault(source_id, {})
            if info.get("ok"):
                entry["last_success"] = run["finished_at"]
                entry["last_cover"] = info.get("cover")
                entry.pop("last_error", None)
            else:
                entry["last_error"] = {"at": run["finished_at"], "message": info.get("error")}
        _write_json(path, status)


# ---------------------------------------------------------------- 내부 도구


def _in_range(row: dict, source: Source, start: str, end: str) -> bool:
    d = parse_date(row.get(source.date_field))
    return d is not None and start <= d <= end


def _sort_key(row: dict, source: Source) -> tuple:
    return (parse_date(row.get(source.date_field)) or "", json.dumps(row, ensure_ascii=False, sort_keys=True))


def _months_in(start: str, end: str) -> list[str]:
    months, y, m = [], int(start[:4]), int(start[5:7])
    while f"{y:04d}-{m:02d}" <= end[:7]:
        months.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return months


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def _write_json(path: Path, data) -> None:
    """임시 파일에 먼저 쓰고 바꿔치기합니다. 쓰는 도중 멈춰도 기존 파일이 깨지지 않습니다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _now() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")
