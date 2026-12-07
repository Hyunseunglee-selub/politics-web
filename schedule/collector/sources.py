"""수집 대상 API 목록.

새 API를 추가하려면 이 파일에 Source를 하나 더하고,
normalize.py에 같은 id의 정리 함수를 만들면 됩니다.

조회 방식(mode)
- "full":         조건 없이 전체를 받습니다. 데이터가 수천 건 이하인 API에 씁니다.
- "newest_first": 가장 최근(먼 미래) 일정부터 페이지를 넘기며 받다가,
                  조회 시작일보다 오래된 일정이 나오면 멈춥니다. 데이터가 많은 API에 씁니다.

어느 방식이든 미래 일정은 기간 제한 없이 API에 있는 것을 모두 받습니다.

수집하지 않기로 한 API와 이유는 docs/api-reference.md에 있습니다.
"""

from __future__ import annotations

from dataclasses import dataclass, field

CURRENT_UNIT_CD = "100022"  # 22대 국회
ASSEMBLY_22_START = "2024-05-30"  # 22대 국회 임기 시작일 (과거 채우기 기본 시작일)


@dataclass(frozen=True)
class Source:
    id: str  # 파일 이름과 데이터에 쓰는 영문 식별자
    name: str  # 국회 API 공식 이름
    code: str  # API 코드 (주소의 마지막 부분)
    date_field: str  # 날짜가 담긴 필드
    mode: str  # 조회 방식
    params: dict = field(default_factory=dict)  # 항상 붙이는 요청값


SOURCES: list[Source] = [
    Source("plenary", "본회의 일정", "nekcaiymatialqlxr", "MEETTING_DATE", "full",
           params={"UNIT_CD": CURRENT_UNIT_CD}),
    # 위원회별 일정은 전체회의·소위원회·공청회·국정조사·기타를 모두 포함합니다.
    Source("committee", "위원회별 일정", "nrsldhjpaemrmolla", "MEETING_DATE", "full",
           params={"UNIT_CD": CURRENT_UNIT_CD}),
    Source("speaker", "국회의장 주요일정", "nhedurlwawoquyxwn", "SCHEDULEDATE", "full"),
    Source("seminar", "국회의원 세미나 일정", "nfcoioopazrwmjrgs", "SDATE", "newest_first"),
    # 의사일정공지·주요정치일정은 국회가 최근 1년치만 제공하므로 지금부터 쌓아둡니다.
    Source("agenda_notice", "의사일정공지", "njlyptmbatwuwjtxf", "WRITE_DATE", "full"),
    Source("political_schedule", "주요정치일정", "nkhynxdkagqtlgsqg", "WRITE_DATE", "full"),
    # 기자회견과 부의장 일정은 이 API에만 있습니다.
    Source("all_schedule", "국회일정 통합 API", "ALLSCHEDULE", "SCH_DT", "newest_first"),
]

SOURCES_BY_ID = {s.id: s for s in SOURCES}
