"""국회의원 정보로 세미나·기자회견의 related_committees(주최 의원의 소속 위원회)를 채웁니다.

    의원 정보 API(nwvrqwxyaytdsfvhu)를 update 때 한 번 받아 data/members.json에 둡니다.
    주최(host) 글에서 의원 이름을 찾아 그 의원의 소속 위원회를 모읍니다.

규칙 (FORMAT.md "related_committees")
- 세미나와 기자회견만 채웁니다. 주최에 의원 이름이 없으면 [].
- 주최 의원이 여러 명이면 소속 위원회를 모두 모읍니다 (겹치면 한 번만).
- 예산결산특별위원회는 그대로, 그 밖의 특별위원회는 "특별위원회"로 적습니다 (committee 항목과 같은 규칙).
- 한 의원 안에서는 상임위원회, 예산결산특별위원회, 특별위원회 순서입니다.
- 같은 이름의 의원이 둘 이상이면 주최에 적힌 정당으로 고릅니다. 정당이 없으면 그 의원은 건너뜁니다.
- 소속 위원회는 바뀌므로 지금 일정(14일 전부터)만 지금 정보로 채웁니다.
  그보다 지난 일정은 지난번에 내보낸 값을 그대로 둡니다.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .client import AssemblyClient, get_all

MEMBER_API = "nwvrqwxyaytdsfvhu"
FILL_TYPES = ("세미나", "기자회견")
GENERIC_SPECIAL = "특별위원회"
BUDGET_COMMITTEE = "예산결산특별위원회"

# "홍길동 의원(국민의힘) 외", "홍길동·김철수 의원실 등"
_HOST_PART = re.compile(r"^(?P<names>.+?)\s*(?:국회)?의원(?:실)?\s*(?:\((?P<party>[^()]*)\))?\s*(?:외|등)?\s*$")


def fetch(client: AssemblyClient, path: Path) -> int:
    """의원 정보를 받아 저장합니다. 받은 의원 수를 돌려줍니다."""
    rows = get_all(client, MEMBER_API, {})
    members = [{"name": (r.get("HG_NM") or "").strip(),
                "party": (r.get("POLY_NM") or "").strip(),
                "committees": committees_of(r.get("CMITS") or "")}
               for r in rows if (r.get("HG_NM") or "").strip()]
    if len(members) < 250:  # 300명 가까이 있어야 정상입니다.
        raise ValueError(f"의원 정보가 {len(members)}명뿐입니다.")
    members.sort(key=lambda m: (m["name"], m["party"]))
    text = json.dumps(members, ensure_ascii=False, indent=1) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")
    return len(members)


def load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def committees_of(cmits: str) -> list[str]:
    """API의 CMITS 글("교육위원회, 예산결산특별위원회")을 최종 위원회 이름 목록으로 바꿉니다."""
    out: list[str] = []
    for name in cmits.split(","):
        name = name.strip()
        if not name:
            continue
        if name.endswith(GENERIC_SPECIAL) and name != BUDGET_COMMITTEE:
            name = GENERIC_SPECIAL
        if name not in out:
            out.append(name)
    # 상임위원회 먼저, 그다음 예산결산특별위원회, 특별위원회 순
    return sorted(out, key=lambda n: (n == BUDGET_COMMITTEE) + 2 * (n == GENERIC_SPECIAL))


def host_members(host: str) -> list[tuple[str, str]]:
    """주최 글에서 (의원 이름, 정당) 목록을 뽑습니다. 정당이 적혀 있지 않으면 ""."""
    found = []
    for part in host.split(","):
        match = _HOST_PART.match(part.strip())
        if not match:
            continue
        party = (match.group("party") or "").strip()
        for name in match.group("names").split("·"):
            name = name.strip()
            if name:
                found.append((name, party))
    return found


def related_committees(host: str, members: list[dict]) -> list[str]:
    by_name: dict[str, list[dict]] = {}
    for m in members:
        by_name.setdefault(m["name"], []).append(m)
    out: list[str] = []
    for name, party in host_members(host):
        candidates = by_name.get(name, [])
        if len(candidates) > 1:
            candidates = [m for m in candidates if party and m["party"] == party]
        if len(candidates) != 1:
            continue
        for committee in candidates[0]["committees"]:
            if committee not in out:
                out.append(committee)
    return out


def fill(events: list[dict], members: list[dict], previous: list[dict], current_start: str) -> None:
    """events의 related_committees를 채웁니다 (그 자리에서 바꿈).

    current_start(14일 전) 이후 일정은 지금 의원 정보로, 그 전 일정은 지난번 값으로 채웁니다.
    의원 정보를 아직 받지 못했으면(members가 비었으면) 지난번 값을 그대로 둡니다.
    """
    before = {e["id"]: e.get("related_committees") or [] for e in previous}
    for e in events:
        if e.get("type") not in FILL_TYPES:
            continue
        if members and e["date"] >= current_start:
            e["related_committees"] = related_committees(e.get("host") or "", members)
        else:
            e["related_committees"] = list(before.get(e["id"], []))
