"""한국천문연구원 API 연결 확인 (python -m collector kasi-check).

인증키가 작동하는지, 공휴일이 몇 개 오는지, 기념일 목록의 날짜 표(year_dates)가 API와 맞는지 출력합니다.
인증키와 요청 주소는 출력하지 않습니다.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .kasi import LUNAR, SPECIAL_DAYS, KasiClient, KasiError, locdate

# 잡절·절기 API의 이름 → year_dates 표의 이름
_SUNDRY = {"정월대보름": "음력 1월 15일", "한식": "한식", "단오": "음력 5월 5일", "칠석": "음력 7월 7일"}


def run(years: list[int], list_path: Path) -> int:
    try:
        client = KasiClient()
    except KasiError as e:
        print(f"[실패] {e}")
        return 2
    table = json.loads(list_path.read_text(encoding="utf-8")).get("year_dates", {})
    ok = True

    for year in years:
        print(f"\n===== {year}년 =====")
        # 1. 공휴일
        try:
            holidays = []
            for month in range(1, 13):
                holidays += client.items(SPECIAL_DAYS, "getRestDeInfo", solYear=year, solMonth=f"{month:02d}")
            print(f"[공휴일] {len(holidays)}개")
            for item in holidays:
                print(f"  {locdate(item)} {item.get('dateName', '')} (휴일 여부 {item.get('isHoliday', '')})")
        except KasiError as e:
            ok = False
            print(f"[공휴일 실패] {e}")
            if "SERVICE_KEY" in str(e):
                print("  → 인증키가 아직 등록되지 않았거나 틀렸습니다. 신청 직후라면 1~2시간 뒤 다시 실행해 주세요.")
                return 1

        # 2. 잡절·24절기 → 날짜 표와 비교
        for operation, label in (("getSundryDayInfo", "잡절"), ("get24DivisionsInfo", "24절기")):
            try:
                found = []
                for month in range(1, 13):
                    found += client.items(SPECIAL_DAYS, operation, solYear=year, solMonth=f"{month:02d}")
                names = sorted({str(i.get("dateName", "")) for i in found})
                print(f"[{label}] {len(found)}개: {', '.join(names)}")
                for item in found:
                    name = str(item.get("dateName", "")).strip()
                    key = _SUNDRY.get(name) if label == "잡절" else ("동지" if name == "동지" else None)
                    if key:
                        mine = (table.get(key) or {}).get(str(year), "(표에 없음)")
                        mark = "같음" if mine == locdate(item) else "다름"
                        print(f"  {name}: API {locdate(item)} / 우리 표 {mine} → {mark}")
            except KasiError as e:
                ok = False
                print(f"[{label} 실패] {e}")

        # 3. 기념일 정보 (개수만)
        try:
            count = sum(len(client.items(SPECIAL_DAYS, "getAnniversaryInfo", solYear=year, solMonth=f"{m:02d}"))
                        for m in range(1, 13))
            print(f"[기념일 정보] {count}개")
        except KasiError as e:
            ok = False
            print(f"[기념일 정보 실패] {e}")

        # 4. 음양력 정보: 날짜 표의 음력 날짜를 양력으로 바꿔 비교
        for key in table:
            m = re.match(r"^음력 (\d+)월 (\d+)일$", key)
            if not m:
                continue
            try:
                items = client.items(LUNAR, "getSolCalInfo", lunYear=year,
                                     lunMonth=f"{int(m.group(1)):02d}", lunDay=f"{int(m.group(2)):02d}")
            except KasiError as e:
                ok = False
                print(f"[음양력 실패] {e}")
                if "SERVICE" in str(e):
                    print("  → '한국천문연구원_음양력 정보' 활용신청이 필요하거나 아직 승인 전입니다.")
                break
            solar = [f"{i.get('solYear')}-{int(i.get('solMonth')):02d}-{int(i.get('solDay')):02d}"
                     + (" (윤달)" if str(i.get("lunLeapmonth", "")) == "윤" else "") for i in items]
            mine = (table.get(key) or {}).get(str(year), "(표에 없음)")
            mark = "같음" if mine in solar else "다름"
            print(f"[음양력] {key}: API {', '.join(solar) or '없음'} / 우리 표 {mine} → {mark}")

    print(f"\n요청 {client.request_count}번")
    return 0 if ok else 1
