"""명령줄 실행 진입점.

    python -m collector update      최근 7일부터 미래 끝까지 갱신 (매시간 실행용)
    python -m collector backfill    22대 국회 시작(2024-05-30)부터 과거 데이터 채우기 (처음 한 번)
    python -m collector rebuild     원본(raw)에서 정리본(events) 다시 만들기
    python -m collector export      화면이 읽는 최종 파일(data/schedule.json 등) 만들기
    python -m collector sources     수집 대상 API 목록 보기
    python -m collector view        수집 결과를 브라우저 화면으로 확인
    python -m collector kasi-check  한국천문연구원 API(공휴일·음력) 연결 확인
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from .client import AssemblyApiError, AssemblyClient
from .fetch import fetch_source
from .sources import ASSEMBLY_22_START, SOURCES, SOURCES_BY_ID
from .storage import KST, Store, SuspiciousEmptyResult


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m collector", description="국회 일정 수집기")
    parser.add_argument("--data-dir", default="data", help="저장 폴더 (기본: data)")
    sub = parser.add_subparsers(dest="command", required=True)

    update = sub.add_parser("update", help="최근 일정부터 미래 끝까지 갱신")
    update.add_argument("--past-days", type=int, default=7, help="다시 확인할 지난 일수 (기본 7)")
    update.add_argument("--only", help="일부 API만 (쉼표로 구분, 예: plenary,seminar)")
    update.add_argument("--out", default="../data",
                        help="지난번에 내보낸 파일 폴더. 앞으로의 일정이 사라졌는지 확인할 때 씁니다 (기본: ../data)")
    update.add_argument("--recheck-wait", type=int, default=180,
                        help="앞으로의 일정이 사라졌을 때 다시 확인하기 전 기다릴 초 (기본 180, 0이면 다시 확인 안 함)")

    backfill = sub.add_parser("backfill", help="과거 데이터 채우기")
    backfill.add_argument("--since", default=ASSEMBLY_22_START,
                          help=f"시작 날짜 (기본: 22대 국회 시작 {ASSEMBLY_22_START})")
    backfill.add_argument("--only", help="일부 API만 (쉼표로 구분)")

    sub.add_parser("rebuild", help="원본에서 정리본 다시 만들기")

    export = sub.add_parser("export", help="화면이 읽는 최종 파일 만들기 (FORMAT.md 형식)")
    export.add_argument("--out", default="../data", help="내보낼 폴더 (기본: 저장소 맨 위 data)")
    export.add_argument("--manual-dir", default="manual", help="관리자 수정 폴더 (기본: schedule/manual)")
    sub.add_parser("sources", help="수집 대상 API 목록")
    kasi = sub.add_parser("kasi-check", help="한국천문연구원 API(공휴일·음력) 연결 확인")
    kasi.add_argument("--years", default="", help="확인할 해 (쉼표로 구분, 기본: 올해와 내년)")

    view = sub.add_parser("view", help="수집 결과를 브라우저 화면으로 확인")
    view.add_argument("--port", type=int, default=8000, help="화면 주소의 포트 번호 (기본 8000)")
    view.add_argument("--no-browser", action="store_true", help="브라우저를 자동으로 열지 않음")

    args = parser.parse_args(argv)
    store = Store(Path(args.data_dir))

    if args.command == "sources":
        for s in SOURCES:
            print(f"{s.id:20} {s.code:20} {s.mode:13} {s.name}")
        return 0
    if args.command == "view":
        from .viewer import serve
        return serve(Path(args.data_dir), args.port, open_browser=not args.no_browser)
    if args.command == "kasi-check":
        from .kasi_check import run as kasi_check
        this_year = datetime.now(KST).year
        years = [int(y) for y in args.years.split(",") if y.strip()] or [this_year, this_year + 1]
        return kasi_check(years, Path("manual") / "anniversaries.json")
    if args.command == "export":
        return run_export(Path(args.data_dir), Path(args.out), Path(args.manual_dir))
    if args.command == "rebuild":
        result = store.rebuild_events()
        print(f"정리본 다시 만들기 완료: {result['months']}개월, 정리 실패 행 {result['problems']}건")
        return 0

    try:
        today = datetime.now(KST).date()
        start = today - timedelta(days=args.past_days) if args.command == "update" else date.fromisoformat(args.since)
        sources = _select(args.only)
        client = AssemblyClient(load_api_key())
    except (ValueError, AssemblyApiError) as error:
        print(f"실행할 수 없습니다: {error}", file=sys.stderr)
        return 2

    recheck = None
    if args.command == "update" and args.recheck_wait > 0:
        recheck = (Path(args.out), args.recheck_wait)
    return run(store, client, sources, start, args.command, recheck)


def run(store: Store, client: AssemblyClient, sources, start: date, run_type: str,
        recheck: tuple[Path, int] | None = None) -> int:
    started_at = datetime.now(KST).isoformat(timespec="seconds")
    print(f"조회 범위: {start} ~ 마지막 일정까지 ({'과거 채우기' if run_type == 'backfill' else '정기 갱신'})")
    touched: set[str] = set()
    per_source: dict[str, dict] = {}

    _fetch_all(store, client, sources, start, touched, per_source)
    if any(s.id == "political_schedule" for s in sources) and per_source.get("political_schedule", {}).get("ok"):
        per_source["political_schedule"] = _download_party(store, per_source["political_schedule"])
    store.rebuild_events(touched)
    _fetch_members(store, client)
    _fetch_kasi(store)

    if recheck:
        # 5-4 결정: 앞으로의 일정이 사라졌으면 몇 분 뒤 그 API만 다시 받아 확인합니다.
        from .export import recheck_sources
        from .party import load_all
        out_dir, wait = recheck
        ids = recheck_sources(store.root / "events", out_dir, datetime.now(KST).date(), load_all(store.root / "party"),
                              Path("manual"))
        again = [s for s in sources if s.id in ids and per_source.get(s.id, {}).get("ok")]
        if again:
            print(f"앞으로의 일정이 사라진 API {len(again)}개: {wait}초 뒤 다시 확인합니다.")
            time.sleep(wait)
            _fetch_all(store, client, again, start, touched, per_source)

    rebuilt = store.rebuild_events(touched)
    failures = [sid for sid, info in per_source.items() if not info["ok"]]
    store.update_status({
        "started_at": started_at,
        "finished_at": datetime.now(KST).isoformat(timespec="seconds"),
        "type": run_type,
        "start": start.isoformat(),
        "requests": client.request_count,
        "failed_sources": failures,
    }, per_source)

    print(f"정리본 갱신: {len(touched)}개월 (정리 실패 행 {rebuilt['problems']}건)")
    print(f"API 요청 {client.request_count}회, 실패한 API {len(failures)}개")
    # 실패가 하나라도 있으면 종료 코드 1 → 자동 실행에서 알림을 받을 수 있습니다.
    return 1 if failures else 0


def _fetch_all(store: Store, client: AssemblyClient, sources, start: date, touched: set, per_source: dict) -> None:
    for source in sources:
        before = client.request_count
        try:
            result = fetch_source(client, source, start)
            if result.cover is None:
                print(f"  [건너뜀] {source.name}: 조회 범위에 해당하는 데이터 없음")
                per_source[source.id] = {"ok": True, "cover": None}
                continue
            saved = store.replace_range(source, result.cover, result.rows)
        except (AssemblyApiError, SuspiciousEmptyResult) as error:
            print(f"  [실패] {source.name}: {error}")
            per_source[source.id] = {"ok": False, "error": str(error)}
            continue
        touched.update(saved["changed_months"])
        per_source[source.id] = {"ok": True, "cover": [result.cover[0], saved["end"]]}
        note = f", 날짜를 알 수 없어 제외 {result.dropped}건" if result.dropped else ""
        print(f"  [성공] {source.name}: {result.cover[0]}~{saved['end']} "
              f"{saved['before']}건 → {saved['after']}건 (요청 {client.request_count - before}회{note})")


def _fetch_members(store: Store, client: AssemblyClient) -> None:
    """의원 정보를 받습니다 (요청 1회). 실패하면 지난번 파일을 그대로 쓰고, 실행은 실패로 보지 않습니다."""
    from .members import fetch
    try:
        count = fetch(client, store.root / "members.json")
        print(f"  [의원 정보] {count}명")
    except (AssemblyApiError, ValueError) as error:
        print(f"  [의원 정보] 받기 실패, 지난번 정보를 씁니다: {error}")


def _fetch_kasi(store: Store) -> None:
    """한국천문연구원 공휴일·음력 날짜를 하루 한 번 받습니다. 실패해도 실행은 실패로 보지 않습니다."""
    if not os.environ.get("HOLIDAY_API_KEY"):
        print("  [공휴일·음력] HOLIDAY_API_KEY가 없어 건너뜁니다.")
        return
    import json
    from . import anniversaries
    from .kasi import KasiClient, fetch_daily
    today = datetime.now(KST).date()
    try:
        table = json.loads(Path("manual/anniversaries.json").read_text(encoding="utf-8")).get("year_dates") or {}
    except (OSError, json.JSONDecodeError):
        table = {}
    client = KasiClient()
    years = list(range(anniversaries.START.year, today.year + 2))
    try:
        result = fetch_daily(client, store.root / "kasi.json", years, list(table), today.isoformat())
    except Exception as error:  # 국회 일정 갱신은 계속해야 하므로 어떤 오류든 여기서 멈춥니다.
        print(f"  [공휴일·음력] 받기 실패, 지난번 정보를 씁니다: {type(error).__name__}")
        return
    if not result["fetched"]:
        return
    print(f"  [공휴일·음력] 받음 (요청 {client.request_count}회, 문제 {len(result['problems'])}건)")
    for problem in result["problems"][:5]:
        print(f"    - {problem}")


def _download_party(store: Store, info: dict) -> dict:
    """주요정치일정 공지의 첨부 엑셀 중 아직 받지 않은 것을 받습니다."""
    from .party import attachment_urls, download_missing
    rows = []
    for month in sorted(store.raw_months()):
        rows.extend(store.load_raw("political_schedule", month))
    result = download_missing(attachment_urls(rows), store.root / "party")
    print(f"  [정당 주요일정] 첨부파일 새로 받음 {len(result['downloaded'])}개, 실패 {len(result['failed'])}개")
    if result["failed"]:
        days = ", ".join(f["date"] for f in result["failed"][:5])
        return {"ok": False, "error": f"첨부파일 받기 실패 {len(result['failed'])}개 ({days})"}
    return info


def run_export(data_dir: Path, out_dir: Path, manual_dir: Path | None = None) -> int:
    from .export import export
    import json
    events_dir = data_dir / "events"
    if not events_dir.is_dir():
        print(f"정리본 폴더가 없습니다: {events_dir}", file=sys.stderr)
        return 2
    status_path = data_dir / "status.json"
    status = json.loads(status_path.read_text(encoding="utf-8")) if status_path.exists() else {}
    now = datetime.now(KST)
    from .party import load_all
    party = load_all(data_dir / "party")
    from .members import load as load_members
    members = load_members(data_dir / "members.json")
    from .kasi import load as load_kasi
    kasi = load_kasi(data_dir / "kasi.json")
    if not members:
        print("[주의] 의원 정보(members.json)가 없어 related_committees는 지난번 값을 그대로 둡니다.")
    result = export(events_dir, status, out_dir, now.date(), now.isoformat(timespec="seconds"), party, manual_dir,
                    members, kasi.get("year_dates"), kasi.get("holidays"))
    print(f"내보내기: 전체 {result['events']}건, 지금 일정 {result['current']}건, 지난 일정 {result['months']}개월")
    t = result["tracked"]
    if t.get("first_run"):
        print("추적: 처음 실행이라 비교 기준이 없습니다.")
    else:
        print(f"추적: 변경 {t['changed']}건, 취소 {t['cancelled']}건, 되살림 {t['restored']}건, 새 일정 {t['added']}건"
              + (f", 취소 판단 미룸: {', '.join(t['held'])}" if t["held"] else ""))
    if result["edit_problems"]:
        print(f"[주의] edits.json 형식 오류 {len(result['edit_problems'])}건 → 마지막으로 맞았던 내용을 씁니다.")
        for problem in result["edit_problems"][:10]:
            print(f"  - {problem}")
    # 알림은 자동 갱신(GitHub Actions)이 이 파일을 읽어 GitHub 이슈로 올립니다.
    import json as _json
    (data_dir / "alerts.json").write_text(_json.dumps(result["alerts"], ensure_ascii=False, indent=1), encoding="utf-8")
    if result["alerts"]:
        print(f"알림 {len(result['alerts'])}건: " + " / ".join(a["title"] for a in result["alerts"][:3]))
    print(f"바뀐 파일 {len(result['written'])}개" + (f": {', '.join(result['written'][:5])}"
          + (" …" if len(result['written']) > 5 else "") if result['written'] else " (내용 변화 없음)"))
    return 0


def load_api_key(env_path: Path = Path(".env")) -> str:
    """환경변수 ASSEMBLY_API_KEY를 먼저 보고, 없으면 .env 파일에서 읽습니다."""
    key = os.environ.get("ASSEMBLY_API_KEY", "").strip()
    if key:
        return key
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("ASSEMBLY_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
                if key and key != "your_api_key_here":
                    return key
    raise ValueError("ASSEMBLY_API_KEY가 없습니다. .env.example을 참고해 .env를 만들어 주세요.")


def _select(only: str | None):
    if not only:
        return SOURCES
    ids = [x.strip() for x in only.split(",") if x.strip()]
    unknown = [x for x in ids if x not in SOURCES_BY_ID]
    if unknown:
        raise ValueError(f"알 수 없는 API id: {', '.join(unknown)} (목록: python -m collector sources)")
    return [SOURCES_BY_ID[x] for x in ids]


if __name__ == "__main__":
    sys.exit(main())
