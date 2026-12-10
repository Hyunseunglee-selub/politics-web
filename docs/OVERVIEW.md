## 무엇을 만드나요

국회 일정과 이번 주 예상 정치 이슈를 **한 화면**에서 보여주는 팀 내부용 웹페이지입니다.
작게 만들어 먼저 인터넷에 띄우고, 매주 조금씩 기능을 키웁니다.

- 사이트: https://politics-web-beta.vercel.app
- 저장소: [selub-team/politics-web](https://github.com/selub-team/politics-web) (공개 저장소라 비밀값은 절대 올리지 않아요)

## 누가 무엇을 맡나요

| 담당 | 폴더 | 결과물 | 자동 실행 |
| --- | --- | --- | --- |
| 팀원 | `schedule/` | `data/schedule.json` (국회 일정, 기념일) | GitHub Actions, 10분마다 (cron-job.org가 실행 요청) |
| 팀장 | `issues/` | `data/issues.json` (이번 주 예상 이슈) | GitHub Actions, 매일 오전 6시 |
| 팀장 | `web/` | 웹페이지 화면 | Vercel이 push마다 배포 |

## 어떻게 돌아가나요

1. 팀원 코드가 열린국회정보 API에서 국회 일정을 받아, 14일 전부터 앞으로의 일정은 `data/schedule.json`에, 지난 일정은 `data/schedule-archive/`에 달마다 저장해요. 형식은 `schedule/FORMAT.md`에 있어요.
2. 팀장 코드(`issues/make_issues.py`)가 정치 뉴스 RSS와 국회 일정을 OpenAI에 주고 이슈 3~5개를 골라 `data/issues.json`에 저장해요.
3. 웹페이지(`web/index.html`)는 두 JSON 파일을 GitHub에서 바로 읽어 보여 줘요. 그래서 데이터만 바뀌면 Vercel 배포를 건너뛰어요.
4. 이 노션 페이지는 사람이 push 할 때마다 저장소 문서로 새로 만들어져요.

## 쓰는 도구

- GitHub: 코드 보관, Actions로 자동 실행
- Vercel: 웹페이지 배포
- 열린국회정보 API: 국회 일정 (인증키는 GitHub Secrets에 보관)
- OpenAI API: 이슈 예상 (키는 GitHub Secrets `OPENAI_API_KEY`에 보관)
- Claude: 팀원 각자 코딩 도우미로 사용. 작업 전 저장소의 `CLAUDE.md`를 읽게 해요.

## 새로 온 팀원이라면

1. 아래 "2. 구조와 규칙"을 먼저 읽어 주세요. 팀이 정한 약속이 모두 여기 있어요.
2. 쓰는 AI에게는 저장소의 `CLAUDE.md`, `docs/HISTORY.md`, `docs/TODO.md`를 읽게 하면 지금까지의 경과를 알 수 있어요.
3. 비밀값(키, 토큰)은 담당자에게 따로 받고, 파일이나 노션에 적지 마세요.
