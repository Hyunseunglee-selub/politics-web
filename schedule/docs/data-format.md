# 수집기 내부 데이터 형식

> **수집기 내부용 형식입니다. 화면이 읽는 형식은 [`schedule/FORMAT.md`](../FORMAT.md)를 보세요.**
> 이 문서의 파일(`data/events/`, `data/raw/` 등)은 수집기가 작업하면서 쓰는 중간 결과이며, GitHub에 올라가지 않습니다. 화면과 이슈 코드는 저장소 맨 위의 `data/schedule.json`만 읽습니다.

수집기가 만드는 중간 파일과 그 안의 일정 형식입니다.

## 폴더 구조

```
data/
  events/
    index.json          어떤 달에 몇 건이 있는지, 마지막 갱신 시각
    2026-12.json        2026년 12월 일정 (공통 형식)
  raw/
    {API id}/2026-12.json   국회 API 원본 그대로 (문제 확인, 다시 정리할 때 사용)
  status.json           API별 마지막 성공·실패 기록
```

화면은 `events/` 아래 파일만 읽으면 됩니다. 먼저 `index.json`으로 어떤 달이 있는지 확인하고, 보여줄 달의 파일을 읽는 방식입니다. 저장소의 확인용 화면(`viewer/index.html`, `python -m collector view`)이 이 방식으로 만들어져 있으니 참고하세요.

## events/{YYYY-MM}.json

```json
{
  "month": "2026-12",
  "count": 328,
  "events": [ 일정, 일정, ... ]
}
```

일정은 날짜 → 시작 시각 → API → 제목 순으로 정렬되어 있습니다. 시각이 없는 일정은 그날의 맨 뒤에 옵니다.

## 일정 1건

| 필드 | 설명 | 예시 |
|---|---|---|
| `id` | 일정 식별값 (16자리). 같은 API 안에서 고유 | `"e545673e16656781"` |
| `source` | 어느 API에서 왔는지 (아래 표) | `"plenary"` |
| `source_name` | API 공식 이름 | `"본회의 일정"` |
| `kind` | 일정 종류 | `"본회의"`, `"위원회"`, `"세미나"`, `"기자회견"` |
| `date` | 날짜 | `"2026-12-02"` |
| `start_time` | 시작 시각. 시각으로 해석할 수 없으면 `null` | `"14:00"` |
| `end_time` | 종료 시각. 원본에 있을 때만 | `"17:00"` 또는 `null` |
| `time_text` | 원본 시간 글 그대로 | `"본회의 산회 직후"` |
| `title` | 제목 | `"전체회의"` |
| `committee` | 위원회 이름 | `"정보위원회"` |
| `location` | 장소 | `"의원회관 제1소회의실"` |
| `host` | 주최 (세미나, 행사, 공지 작성 부서) | `"김태년 의원실"` |
| `description` | 안건, 설명 등 본문 (HTML 제거, 줄바꿈 유지) | `"1. 법안심사\n2. ..."` |
| `url` | 국회 상세 페이지 링크 | `"https://..."` |
| `ref` | 국회 고유 번호. **여러 API에서 같은 회의는 같은 값** | `"committee:science.na.go.kr:10121508"` |
| `extra` | API별 추가 정보 (아래 표) | `{"session": "제439회국회(정기회)"}` |

비어 있는 값은 빈 글자(`""`)로 옵니다. `start_time`, `end_time`, `ref`만 `null`이 될 수 있습니다.

## API별 source 값과 extra 내용

| source | API | kind | extra에 들어가는 정보 |
|---|---|---|---|
| `plenary` | 본회의 일정 | 본회의 | `session`(회기), `degree`(차수), `unit`(대수) |
| `committee` | 위원회별 일정 | 위원회 | `meeting_type`(전체회의/소위원회/공청회/국정조사/기타), `meeting_type_code`, `session`, `degree`, `committee_code`, `unit` |
| `speaker` | 국회의장 주요일정 | 의장단(국회의장) | `contents`(장소와 나누기 전 원문) |
| `seminar` | 국회의원 세미나 일정 | 세미나 | `image_url`(포스터), `phone` |
| `agenda_notice` | 의사일정공지 | 의사일정공지 | `attachments`(첨부파일 링크 목록) |
| `political_schedule` | 주요정치일정 | 주요정치일정 | `attachments`, `notice_type` |
| `all_schedule` | 국회일정 통합 API | 본회의/위원회/의장단(국회의장)/의장단(부의장)/국회행사/기자회견 | `meeting_type`, `session`, `degree` |

## 화면을 만들 때 알아둘 점

- **`all_schedule`(통합 API)은 다른 API와 겹칩니다.** 이 API에만 있는 것은 `kind`가 `기자회견`, `의장단(부의장)`인 일정입니다. 나머지(`본회의`, `위원회`, `의장단(국회의장)`, `국회행사`)는 각각 `plenary`, `committee`, `speaker`, `seminar`와 같은 일정이며, 정보는 개별 API 쪽이 더 많습니다. 화면에서는 `all_schedule` 중 기자회견과 부의장 일정만 쓰는 방식을 추천합니다.
- 위원회 회의 구분은 `extra.meeting_type`으로 알 수 있습니다. 처음 보는 구분 코드면 `meeting_type`은 비어 있고 `meeting_type_code`에 원래 코드가 남습니다.
- **의사일정공지와 주요정치일정은 공지글입니다.** 실제 일정은 `extra.attachments`의 첨부파일 안에 있습니다.
- `start_time`이 `null`이면 `time_text`를 그대로 보여주면 됩니다(예: "본회의 산회 직후").

## 데이터는 언제 바뀌나

- 정기 갱신(`update`)은 **최근 7일부터 마지막 일정까지** 국회 API와 맞춰 바꿉니다. 미래 일정은 기간 제한 없이 모두 들어오고, 국회 API에서 사라진 일정은 파일에서도 빠집니다.
- 그보다 지난 일정은 바꾸지 않고 그대로 쌓아둡니다. 과거 데이터는 22대 국회 시작(2024-05-30)부터 있습니다.
- 국회 API가 오류를 내면 해당 API는 이전 데이터를 그대로 둡니다. 7일 이상 기간에 있던 일정이 갑자기 0건으로 오는 경우도 오류로 보고 저장하지 않습니다.
