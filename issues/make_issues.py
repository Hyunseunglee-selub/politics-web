# make_issues.py
# 이번 주 정치 이슈를 예상해서 웹페이지용 data/issues.json 을 만듭니다.
#
# step4_newsletter.py 를 바탕으로 만든 새 파일입니다. (step4 원본은 그대로 두었어요)
# step4와 달라진 점:
#   1) 결과를 뉴스레터 글 대신 웹페이지가 읽는 data/issues.json 형식으로 저장합니다.
#   2) 팀원이 만드는 data/schedule.json(국회 일정)을 AI에게 같이 보여 주고,
#      이슈와 관련된 국회 일정을 '일정 번호'로 고르게 합니다. 번호가 진짜 있는지는 코드가 확인해요.
#   3) 버그 2개를 고쳤습니다.
#        - 시간대: 피드의 보도 시각은 끝에 'Z'(세계 표준시)가 붙어 있지만 실제로는 한국 시간이에요.
#          step4는 여기에 9시간을 한 번 더 더해서 시각이 9시간씩 어긋났어요.
#        - 월요일: step4는 월요일에 돌리면 '다음 주'를 7일 뒤로 잡았어요. 이제 월~금에 돌리면 '이번 주'를 만듭니다.
#   4) 같은 근거 기사를 2개 이상 같이 쓰는 이슈는 중복으로 보고 하나만 남깁니다.
#
# 폴더 위치 (politics-web 저장소 안):
#   politics-web/issues/make_issues.py   ← 이 파일
#   politics-web/data/schedule.json      ← 팀원이 만든 국회 일정 (읽기만 해요)
#   politics-web/data/issues.json        ← 이 파일이 만드는 결과
#   politics-web/issues/review_notes.txt ← 팀장이 확인할 검수 메모 (웹페이지에는 안 나가요)
#
# 실행 (politics-web 폴더에서):
#   python issues/make_issues.py            ← 진짜 실행 (API 키 필요)
#   python issues/make_issues.py --check    ← 키 없이 피드와 일정 파일 상태만 확인
#
# API 키는 코드에 쓰지 않고 '환경 변수'로 넣습니다.
#   맥:     export OPENAI_API_KEY="발급받은_키"
#   윈도우: $env:OPENAI_API_KEY="발급받은_키"   (PowerShell)

import json
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from urllib.parse import urlparse

# ---------- 설정 ----------

FEED_URL = "https://akngs.github.io/knews-rss/categories/politics.xml"
FEED_TIME_IS_KST = True  # 피드 시각이 'Z'로 끝나도 실제로는 한국 시간이에요. (2026-12-07 피드에서 확인)
DAYS = 7                 # 최근 며칠치 기사를 볼지
MAX_PER_DAY = 300        # 하루에 AI에게 보낼 최대 기사 수
MAX_CANDIDATES = 8       # AI에게 받을 이슈 후보 수. 검사에서 빠지는 것까지 생각해 넉넉히 받아요.
MAX_ISSUES = 5           # issues.json 에 넣을 최대 이슈 수 (약속: 최소 3, 최대 5)
MIN_ISSUES = 3
MAX_SOURCES = 3          # 이슈당 근거 기사 수
MAX_FEED_AGE_HOURS = 36  # 피드는 하루 한 번쯤 갱신돼요. 이보다 오래됐으면 멈춥니다.
MAX_ISSUE_AGE_DAYS = 3   # 근거 기사 중 하나라도 최근 이 며칠 안이어야 합니다
SCHEDULE_TYPES = {"본회의", "위원회"}   # AI에게 보여 줄 일정 종류 (기자회견·행사는 너무 많아서 뺐어요)
MAX_EVENTS = 300         # AI에게 보여 줄 최대 일정 수
MAX_AGENDA = 4           # 일정 하나당 AI에게 보여 줄 안건 수 (안건이 600건인 일정도 있어서 줄여요)
# gpt-4.1-mini 는 2027-01-14 에 종료됩니다. 지금은 gpt-6.2-sol(성능과 비용의 균형)을 씁니다.
# 비용이 걱정되면 gpt-6.1-terra, 아주 싸게 하려면 gpt-6-luna 로 바꿀 수 있어요. (OPENAI_MODEL 환경 변수로도 바꿔요)
MODEL = os.environ.get("OPENAI_MODEL") or "gpt-6.2-sol"
REASONING_EFFORT = os.environ.get("OPENAI_REASONING_EFFORT") or "medium"   # low / medium / high
# 100만 토큰당 가격($, 입력/출력). 비용 계산을 로그에 보여 주려는 용도이고, 모르는 모델은 계산하지 않아요.
PRICES = {"gpt-6-luna": (0.1, 0.5), "gpt-6.1-terra": (1, 5),
          "gpt-6.2-sol": (2, 10), "gpt-6.2-astra": (8, 40)}

HERE = Path(__file__).resolve().parent          # issues 폴더
DATA_DIR = HERE.parent / "data"
SCHEDULE_FILE = DATA_DIR / "schedule.json"
ISSUES_FILE = DATA_DIR / "issues.json"
NOTES_FILE = HERE / "review_notes.txt"
RAW_FILE = HERE / "last_ai_output.json"

RISKY_WORDS = ["내년", "총선", "대선", "재보선", "지방선거",
               "종료", "완료", "마무리", "마쳤", "끝났",
               "전 서울시장", "전 대통령", "전 장관", "전 총리", "전 대표"]
RELATIVE_WORDS = ["오늘", "내일", "모레", "어제", "금일"]
DAY_NAMES = ["월", "화", "수", "목", "금", "토", "일"]


def now_utc():
    """지금 시각(세계 표준시). 계산은 모두 세계 표준시로 하고, 보여 줄 때만 한국 시간으로 바꿔요."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_kst(dt):
    return dt + timedelta(hours=9)


def fmt_day(d):
    return "{}/{}({})".format(d.month, d.day, DAY_NAMES[d.weekday()])


# ---------- 1. 기사 수집 ----------

def clean_text(s):
    s = unescape(unescape(s))
    names = {"quot": '"', "middot": "·", "hellip": "…", "lt": "<", "gt": ">", "amp": "&"}
    s = re.sub(r"(quot|middot|hellip|lt|gt|amp);", lambda m: names[m.group(1)], s)
    return s.strip()


def fetch_feed(url):
    # 시험할 때는 FEED_FILE=파일경로 로 내 컴퓨터의 RSS 파일을 읽을 수 있어요.
    if os.environ.get("FEED_FILE"):
        return Path(os.environ["FEED_FILE"]).read_bytes()
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as res:
        return res.read()


def parse_articles(xml_bytes):
    root = ET.fromstring(xml_bytes)
    articles = []
    for item in root.iter("item"):
        title = clean_text(item.findtext("title") or "")
        link = unescape((item.findtext("link") or "").strip())
        pub = (item.findtext("pubDate") or "").strip()
        try:
            pub_dt = datetime.strptime(pub, "%Y-%m-%dT%H:%M:%S.%fZ")
        except ValueError:
            continue
        if FEED_TIME_IS_KST:
            pub_dt -= timedelta(hours=9)     # 한국 시간 → 세계 표준시로 맞춰 둡니다
        articles.append({"title": title, "link": link, "pub": pub_dt,
                         "source": urlparse(link).netloc})
    return articles


def kst_day(a):
    return to_kst(a["pub"]).strftime("%m/%d")


def sample_by_day(in_window):
    """날짜별로 최대 MAX_PER_DAY개만 골라, 하루치가 전체를 독차지하지 못하게 합니다."""
    by_day = {}
    for a in in_window:
        by_day.setdefault(kst_day(a), []).append(a)
    picked = []
    for items in by_day.values():
        if len(items) <= MAX_PER_DAY:
            picked += items
        else:
            step = len(items) / MAX_PER_DAY
            picked += [items[int(i * step)] for i in range(MAX_PER_DAY)]
    picked.sort(key=lambda a: a["pub"], reverse=True)
    return picked


def feed_report(in_window, sent):
    newest = in_window[0]["pub"]
    age_h = (now_utc() - newest).total_seconds() / 3600
    lines = ["피드의 가장 최근 기사: {} (한국시간) - 지금으로부터 {:.1f}시간 전".format(
        to_kst(newest).strftime("%m/%d %H:%M"), age_h),
        "최근 {}일 안의 기사 {}건 중 AI에게 보낼 기사 {}건".format(DAYS, len(in_window), len(sent)),
        "날짜별 기사 수(한국시간):"]
    counts = {}
    for a in in_window:
        counts[kst_day(a)] = counts.get(kst_day(a), 0) + 1
    for day in sorted(counts, reverse=True):
        lines.append("   {}: {}건".format(day, counts[day]))
    return age_h, "\n".join(lines)


# ---------- 2. 대상 주간 ----------

def get_week_range():
    """대상 주간(월~일)을 계산합니다.
    월~금에 돌리면 '이번 주', 토·일에 돌리면 '다가오는 주'를 만듭니다.
    시험할 때는 WEEK_START=2026-12-07 처럼 월요일을 직접 줄 수 있어요."""
    env = os.environ.get("WEEK_START")
    if env:
        start = datetime.strptime(env, "%Y-%m-%d")
    else:
        now = to_kst(now_utc())
        today = datetime(now.year, now.month, now.day)
        if today.weekday() >= 5:                              # 토(5), 일(6)
            start = today + timedelta(days=7 - today.weekday())
        else:
            start = today - timedelta(days=today.weekday())   # 이번 주 월요일
    return start, start + timedelta(days=6)


# ---------- 3. 국회 일정 (팀원의 schedule.json) ----------

def load_schedule(start, end):
    """schedule.json 에서 대상 주간의 본회의·위원회 일정을 꺼내 E1, E2 ... 번호를 붙입니다.
    파일이 없거나 깨져 있어도 멈추지 않고, 일정 연결 없이 진행합니다."""
    notes = []
    if not SCHEDULE_FILE.exists():
        return [], ["[주의] {} 파일이 없어요. 관련 국회 일정 연결 없이 만듭니다.".format(SCHEDULE_FILE)]
    try:
        data = json.loads(SCHEDULE_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        return [], ["[주의] schedule.json 을 읽지 못했어요({}). 일정 연결 없이 만듭니다.".format(e)]
    notes.append("국회 일정 파일 갱신 시각: {}".format(data.get("updated_at", "알 수 없음")))
    for fs in data.get("failed_sources") or []:   # 새 형식: 수집에 실패한 일정 종류
        notes.append("[주의] 일정 수집 실패 중인 종류: {} (마지막 성공 {})".format(
            fs.get("type", "?"), fs.get("last_success", "알 수 없음")))
    events, seen_ids = [], set()
    for ev in data.get("events") or []:
        try:
            d = datetime.strptime(str(ev.get("date", "")), "%Y-%m-%d")
        except ValueError:
            continue
        if not (start <= d <= end) or ev.get("type") not in SCHEDULE_TYPES:
            continue
        if ev.get("status") == "취소":             # 취소된 일정은 이슈 근거로 쓰지 않아요
            continue
        if ev.get("id") and ev["id"] in seen_ids:  # 같은 일정이 두 파일에 있으면 한 번만
            continue
        seen_ids.add(ev.get("id"))
        events.append(ev)
    # 날짜 → 시작 시각 순으로 정리해요. (시각이 없으면 그날 맨 뒤)
    events.sort(key=lambda e: (e["date"], e.get("start_time") or e.get("time") or "99:99"))
    if len(events) > MAX_EVENTS:
        notes.append("[주의] 일정이 {}건이라 앞의 {}건만 AI에게 보냈어요.".format(len(events), MAX_EVENTS))
        events = events[:MAX_EVENTS]
    for i, ev in enumerate(events, start=1):
        ev["id_"] = "E{}".format(i)   # 새 형식의 id(고유값)와 겹치지 않게 id_ 로 둡니다
        # issues.json 약속: "YYYY-MM-DD 위원회이름" 또는 "YYYY-MM-DD type"
        name = ev.get("committee") or ev.get("type")
        if name == "특별위원회" and ev.get("special_committee"):
            name = ev["special_committee"]           # 한시적 특위는 실제 이름으로
        ev["label"] = "{} {}".format(ev["date"], name)
    notes.append("AI에게 보여 준 이번 주 국회 일정(본회의·위원회): {}건".format(len(events)))
    return events, notes


def event_lines(events):
    lines = []
    for ev in events:
        d = datetime.strptime(ev["date"], "%Y-%m-%d")
        # 새 형식은 start_time / end_time / time_text, 옛 형식은 time / time_note 입니다. 둘 다 읽어요.
        start_t = ev.get("start_time") or ev.get("time") or ""
        if start_t and ev.get("end_time"):
            when = "{}~{}".format(start_t, ev["end_time"])
        else:
            when = start_t or ev.get("time_text") or ev.get("time_note") or "시간 미정"
        name = ev.get("committee") or ev.get("type")
        if name == "특별위원회" and ev.get("special_committee"):
            name = ev["special_committee"]
        sub = ev.get("subtype") or ""
        agenda = ev.get("agenda") or []
        agenda_text = ", ".join(agenda[:MAX_AGENDA])
        if len(agenda) > MAX_AGENDA:
            agenda_text += " 외 {}건".format(len(agenda) - MAX_AGENDA)
        status = " (시간·장소 변경됨)" if ev.get("status") == "변경" else ""
        lines.append("[{}] {} {} {}{} | {}{}{}".format(
            ev["id_"], fmt_day(d), when, name, " " + sub if sub else "", ev.get("title", ""),
            status, " | 안건: " + agenda_text if agenda_text else ""))
    return "\n".join(lines) if lines else "(이번 주 국회 일정 정보 없음)"


# ---------- 4. AI에게 질문 ----------

PROMPT_TEMPLATE = """당신은 국회 보좌진 등 국회에서 일하는 사람들을 위한 '이번 주 정치 이슈' 편집자입니다.
오늘은 __TODAY__입니다. 대상 주간은 __START__ ~ __END__입니다.
아래에 (가) 최근 __DAYS__일간 정치 기사 제목 목록과 (나) 대상 주간의 국회 일정 목록이 있습니다.
기사 제목과 국회 일정만 근거로, 대상 주간에 정치권에서 중요해질 이슈를 예상하고 반드시 아래 JSON 형식으로만 답하세요.

{
  "issues": [ {"title": "이슈 제목 (30자 안팎)",
               "summary": "왜 이번 주에 이슈가 될지 2~3문장",
               "relevance": "국회 보좌진에게 중요한 이유 한 줄",
               "next_week": "대상 주간에 이 이슈가 전개될 구체적 계기 한 줄 (예: 본회의 표결, 청문회, 발의 예정일)",
               "events": ["관련 국회 일정 번호, 예: E3"],
               "sources": [기사번호] } ]
}

이슈를 고르는 기준:
- 국회가 직접 하는 일(본회의, 상임위, 청문회, 국정조사, 특검, 법안, 예산)과 연결되는 이슈, 여야 지도부의 중요한 결정, 여러 언론이 비중 있게 다뤄 의원실에 문의가 올 만한 이슈를 고르세요.
- 제외: 개인 신변이나 사건사고, 연예·스포츠, 파장이 작은 단발성 기사, 이미 결론이 난 일, 이미 끝난 행사.
- 서로 다른 언론사 여러 곳이 다룬 이슈를 우선하세요.
- 대상 주간에 실제로 전개될 구체적 계기가 있는 이슈만 넣으세요. 계기가 없으면 next_week를 비우지 말고 그 이슈를 빼세요.
- 몇 달 뒤의 일정이나 먼 전망은 제외하세요.

규칙:
1. 제목과 일정에 없는 사실, 날짜, 발언을 절대 지어내지 마세요.
2. events에는 (나) 목록에 실제로 있는 번호만, 그 이슈와 직접 관련된 일정만 넣으세요. 관련 일정이 없으면 빈 목록([])으로 두세요. 억지로 연결하지 마세요.
3. summary에는 '전망'임이 드러나는 표현을 쓰세요.
4. 같은 사안은 하나로 묶고, 서로 다른 사건은 섞지 마세요. 같은 인물이나 같은 사안을 다루는 항목은 반드시 하나로 합치세요.
5. 인물 직함은 제목에 나온 것만 쓰고, 없으면 이름만 쓰세요.
6. sources에는 그 내용을 직접 뒷받침하는 기사 번호만, 항목당 최대 3개 넣으세요.
7. 특정 정당에 유리하거나 불리한 표현을 쓰지 말고, 여러 입장은 나란히 적으세요.
8. issues는 중요한 순으로 최대 __MAX__개입니다.
9. 기사 번호 앞의 (월/일 시:분)은 한국 시간 보도 시각입니다. 최근 2~3일 안에 후속 보도가 있는 진행 중인 이슈를 우선하고, 같은 사안이면 가장 늦은 기사를 기준으로 현재 상태를 쓰세요.
10. 제목에 '종료·완료·마무리·확정'이 명시된 경우에만 끝난 일로 쓰세요.
11. '오늘·내일·어제' 같은 상대 표현을 쓰지 말고 날짜(월/일)로 쓰세요. 제목에 '내일'이 있으면 그 기사의 보도일 기준으로 실제 날짜로 바꾸세요.

(가) 기사 목록:
__ARTICLES__

(나) 대상 주간 국회 일정:
__EVENTS__
"""


def build_prompt(recent, events, start, end):
    lines = ["[{}] ({}) {}".format(i, to_kst(a["pub"]).strftime("%m/%d %H:%M"), a["title"])
             for i, a in enumerate(recent, start=1)]
    return (PROMPT_TEMPLATE
            .replace("__TODAY__", to_kst(now_utc()).strftime("%Y-%m-%d"))
            .replace("__DAYS__", str(DAYS))
            .replace("__START__", start.strftime("%Y-%m-%d"))
            .replace("__END__", end.strftime("%Y-%m-%d"))
            .replace("__MAX__", str(MAX_CANDIDATES))
            .replace("__ARTICLES__", "\n".join(lines))
            .replace("__EVENTS__", event_lines(events)))


def ask_ai(prompt, api_key):
    """OpenAI에 질문하고 (답 글자, 사용한 토큰 정보)를 돌려줍니다. 나중에 Claude로 바꿀 때는 이 함수만 고치면 돼요."""
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "response_format": {"type": "json_object"},
        "reasoning_effort": REASONING_EFFORT,   # 새 모델은 '얼마나 깊이 생각할지'를 정해요
    }
    for attempt in range(2):
        req = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions", data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + api_key})
        try:
            with urllib.request.urlopen(req, timeout=300) as res:
                data = json.loads(res.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"], data.get("usage") or {}
        except urllib.error.HTTPError as e:
            reason = e.read().decode("utf-8")
            # 모델이 reasoning_effort 를 지원하지 않는다고 하면, 그 항목만 빼고 한 번 더 시도합니다.
            if e.code == 400 and "reasoning_effort" in reason and "reasoning_effort" in payload and attempt == 0:
                print("이 모델은 reasoning_effort 를 받지 않아서 빼고 다시 시도합니다.")
                del payload["reasoning_effort"]
                continue
            print("API 오류 번호:", e.code)
            print("서버가 알려 준 이유:", reason)
            raise SystemExit(1)


def usage_text(usage):
    """사용한 토큰과 대략의 비용을 글로 만듭니다."""
    pin, pout = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
    if not (pin or pout):
        return "사용 토큰 정보를 받지 못했어요."
    text = "사용 토큰: 입력 {:,} / 출력 {:,}".format(pin, pout)
    if MODEL in PRICES:
        cost = pin * PRICES[MODEL][0] / 1e6 + pout * PRICES[MODEL][1] / 1e6
        text += " → 약 ${:.3f} (모델 {})".format(cost, MODEL)
    return text


# ---------- 5. 코드가 검사하는 부분 ----------

def valid_sources(raw, n):
    """AI가 준 근거 번호 중 실제로 있는 번호만 남깁니다. (중복도 제거)"""
    out = []
    for x in raw or []:
        try:
            k = int(x)
        except (ValueError, TypeError):
            continue
        if 1 <= k <= n and k not in out:
            out.append(k)
    return out


def valid_events(raw, events):
    """AI가 준 일정 번호 중 실제로 있는 번호만 남깁니다. 없는 번호는 따로 돌려줘서 메모에 남겨요."""
    by_id = {ev["id_"]: ev for ev in events}
    good, bad = [], []
    for x in raw or []:
        key = str(x).strip().upper()
        if key in by_id:
            if by_id[key] not in good:
                good.append(by_id[key])
        else:
            bad.append(str(x))
    return good, bad


def pick_sources(nums, recent):
    """근거가 많으면 MAX_SOURCES개만 고릅니다. 서로 다른 언론사를 먼저, 그다음 최신순."""
    items = sorted(nums, key=lambda k: recent[k - 1]["pub"], reverse=True)
    chosen, seen = [], set()
    for k in items:
        d = recent[k - 1]["source"]
        if d not in seen:
            chosen.append(k)
            seen.add(d)
        if len(chosen) == MAX_SOURCES:
            return chosen
    for k in items:
        if k not in chosen:
            chosen.append(k)
        if len(chosen) == MAX_SOURCES:
            break
    return chosen


JOB_WORDS = "비서실장|위원장|후보자|대통령|장관|대표|의원|청장|총리|시장|지사|사장|의장|원장|차장"
NOT_NAMES = {"국민의힘", "민주당", "더불어민주당", "여당", "야당", "정부", "국회", "대통령실", "검찰", "경찰"}


def check_text(text, cited_titles, extra="", week=None):
    """글에 나온 '의심 표현'과 '숫자'가 근거(기사 제목, 연결된 일정)에 실제로 있는지 확인합니다."""
    haystack = " ".join(cited_titles) + " " + extra
    warnings = []
    for w in RISKY_WORDS:
        if w in text and w not in haystack:
            warnings.append("근거에 없는 표현: '{}'".format(w))
    for w in RELATIVE_WORDS:
        if w in text:
            warnings.append("상대 시간 표현 '{}'이 있어요. 날짜(월/일)로 바꾸세요".format(w))
    # '12/9' 같은 날짜는 월과 일을 따로 숫자로 보지 않고, 하루 날짜로 한 번에 확인합니다.
    # 인정하는 경우: 근거 제목·연결 일정에 '9일' 또는 '12/9'가 있거나, 대상 주간의 첫날·마지막 날일 때.
    week_edges = set()
    if week:
        week_edges = {(week[0].month, week[0].day), (week[1].month, week[1].day)}
    for m in re.finditer(r"(\d{1,2})/(\d{1,2})", text):
        mo, d = int(m.group(1)), int(m.group(2))
        if not (("{}일".format(d) in haystack) or ("{}/{}".format(mo, d) in haystack) or ((mo, d) in week_edges)):
            warnings.append("날짜 '{}/{}'가 근거 기사 제목이나 연결 일정에 없어요".format(mo, d))
    text_wo_dates = re.sub(r"\d{1,2}/\d{1,2}", " ", text)
    for num in sorted(set(re.findall(r"\d+", text_wo_dates))):
        if num not in haystack:
            warnings.append("근거에 없는 숫자: '{}'".format(num))
    for m in re.finditer(r"([가-힣]{2,4}) (?:[가-힣]{2,8} )?(" + JOB_WORDS + ")", text):
        name, job = m.group(1), m.group(2)
        if name in NOT_NAMES or name not in haystack:
            continue
        if not re.search(re.escape(name) + r".{0,8}?" + job, haystack):
            warnings.append("직함 확인: '{}' 뒤의 '{}'가 근거에 없어요".format(name, job))
    return warnings


GENERIC_WORDS = {"정치권", "여야", "논란", "공방", "전망", "대응", "추진", "쟁점", "관련", "상황",
                 "이슈", "대립", "갈등", "논의", "가운데", "정부", "국회", "민주당", "국민의힘"}


# 너무 흔해서 '같은 사안이다'라는 증거가 안 되는 말들 (근거 기사·일정 연결을 확인할 때 빼요)
COMMON_WORDS = GENERIC_WORDS | {"여당", "야당", "대통령", "의원", "회의", "입장", "주장", "발언", "강조",
                                "예정", "이번", "다음", "최근", "당내", "대한", "위해", "통해", "위원회", "본회의"}


def keywords(text):
    """글에서 뜻 있는 단어(2글자 이상)만 뽑습니다."""
    return {w for w in re.findall(r"[가-힣A-Za-z0-9]{2,}", text) if w not in COMMON_WORDS}


def share_word(words_a, words_b):
    """두 단어 묶음에 겹치는 단어가 있는지 봅니다. '탄핵'과 '탄핵을'처럼 조사가 붙은 경우도 같은 단어로 봐요."""
    for x in words_a:
        for y in words_b:
            if x == y or x.startswith(y) or y.startswith(x):
                return True
    return False


def filter_sources(src, recent, issue_text):
    """이슈 글과 단어가 하나도 안 겹치는 근거 기사는 다른 사건의 기사일 가능성이 커서 뺍니다."""
    issue_words = keywords(issue_text)
    kept, dropped = [], []
    for k in src:
        if share_word(issue_words, keywords(recent[k - 1]["title"])):
            kept.append(k)
        else:
            dropped.append(k)
    return kept, dropped


def filter_events(evs, issue_text):
    """이슈와 단어도, 날짜도 안 겹치는 일정 연결은 엉뚱한 연결일 가능성이 커서 뺍니다."""
    issue_words = keywords(issue_text)
    days = {int(d) for d in re.findall(r"(\d{1,2})일", issue_text)}
    kept, dropped = [], []
    for ev in evs:
        ev_words = keywords(" ".join([ev.get("title", ""), ev.get("committee", ""),
                                      ev.get("special_committee", ""), " ".join(ev.get("agenda") or [])]))
        if share_word(issue_words, ev_words) or int(ev["date"][8:]) in days:
            kept.append(ev)
        else:
            dropped.append(ev)
    return kept, dropped


def similar_issue_notes(issues):
    """제목이 비슷한 이슈 쌍을 알려 줍니다. 합칠지는 사람이 정해요."""
    notes = []
    token_sets = [set(re.findall(r"[가-힣]{3,}", it["title"])) - GENERIC_WORDS for it in issues]
    for i in range(len(issues)):
        for j in range(i + 1, len(issues)):
            shared = token_sets[i] & token_sets[j]
            if shared:
                notes.append("[확인] 이슈 {}위와 {}위가 같은 사안일 수 있음 (공통 단어: {})".format(
                    i + 1, j + 1, ", ".join(sorted(shared))))
    return notes


def event_text(evs):
    """연결된 일정의 날짜·이름·제목을 한 줄로. 숫자 검사에서 '일정에 있는 날짜'를 인정하려고 씁니다."""
    parts = []
    for ev in evs:
        d = datetime.strptime(ev["date"], "%Y-%m-%d")
        parts.append("{} {} {} {}일 {} {}".format(d.year, d.month, d.day, d.day,
                                                 ev.get("label", ""), ev.get("title", "")))
    return " ".join(parts)


def validate(data, recent, events, start, end, now=None):
    """AI가 준 이슈를 검사해서 (통과한 이슈 목록, 검수 메모)를 돌려줍니다."""
    now = now or now_utc()
    notes, issues = [], []
    n = len(recent)

    for it in (data.get("issues") or [])[:MAX_CANDIDATES]:
        title = str(it.get("title", "")).strip()
        summary = str(it.get("summary", "")).strip()
        next_week = str(it.get("next_week", "")).strip()
        relevance = str(it.get("relevance", "")).strip()
        src = valid_sources(it.get("sources"), n)
        if not title or not summary:
            notes.append("[제외] 제목이나 설명이 빈 이슈")
            continue
        if not src:
            notes.append("[제외] '{}': 유효한 근거 기사 없음".format(title))
            continue
        # 이슈와 관련 없어 보이는 근거 기사를 먼저 걸러냅니다.
        src, off_topic = filter_sources(src, recent, title + " " + summary)
        for k in off_topic:
            notes.append("[주의] '{}': 관련 없어 보이는 근거 기사를 뺐어요 → {}".format(title, recent[k - 1]["title"]))
        if not src:
            notes.append("[제외] '{}': 근거 기사가 모두 이슈와 관련 없어 보임".format(title))
            continue
        newest = max(recent[k - 1]["pub"] for k in src)
        if newest < now - timedelta(days=MAX_ISSUE_AGE_DAYS):
            notes.append("[제외] '{}': 근거 기사가 모두 {}일 넘게 지남 (가장 최근 {})".format(
                title, MAX_ISSUE_AGE_DAYS, to_kst(newest).strftime("%m/%d %H:%M")))
            continue
        if not next_week:
            notes.append("[제외] '{}': 이번 주에 전개될 구체적 계기를 AI가 대지 못함".format(title))
            continue
        if re.search(r"내년(?!도)|내후년|하반기|상반기", title + " " + summary + " " + next_week):
            notes.append("[제외] '{}': 먼 시점(내년 등)을 다루는 이슈".format(title))
            continue
        # 같은 근거 기사를 2개 이상 같이 쓰면 같은 사안으로 보고, 순위가 높은 앞 이슈만 남깁니다.
        dup = next((p for p in issues if len(set(p["src_all"]) & set(src)) >= 2), None)
        if dup:
            notes.append("[제외] '{}': '{}'와 근거 기사가 2개 이상 겹쳐 같은 사안으로 봄".format(title, dup["title"]))
            continue

        evs, bad = valid_events(it.get("events"), events)
        evs, off_events = filter_events(evs, title + " " + summary + " " + next_week)
        for ev in off_events:
            notes.append("[주의] '{}': 이슈와 관련 없어 보이는 일정 연결을 뺐어요 → {} {}".format(
                title, ev["label"], ev.get("title", "")))
        if bad:
            notes.append("[주의] '{}': 없는 일정 번호를 AI가 씀 ({}) → 뺐어요".format(title, ", ".join(bad)))
        cited_titles = [recent[k - 1]["title"] for k in src]
        warns = check_text(title + " | " + summary, cited_titles, event_text(evs), week=(start, end))
        if len({recent[k - 1]["source"] for k in src}) < 2:
            warns.append("근거가 한 언론사뿐이에요. 중요한 이슈인지 확인")
        if len(title) > 40:
            warns.append("제목이 {}자예요. 30자 안팎으로 줄이면 화면에서 보기 좋아요".format(len(title)))
        for m in re.finditer(r"(\d{1,2})월\s*(\d{1,2})일|(\d{1,2})/(\d{1,2})|(\d{1,2})일", next_week):
            day = m.group(2) or m.group(4) or m.group(5)
            mo = m.group(1) or m.group(3)
            if mo and (int(mo), int(day)) in {(start.month, start.day), (end.month, end.day)}:
                continue                      # '12/7~12/13 주간'처럼 대상 주간의 첫날·마지막 날은 그대로 인정
            in_titles = (day + "일") in " ".join(cited_titles)
            in_events = any(int(ev["date"][8:]) == int(day) for ev in evs)
            if not (in_titles or in_events):
                warns.append("계기에 쓴 '{}일'이 근거 기사와 연결된 일정 어디에도 없어요".format(day))
                break
        for w in warns:
            notes.append("[주의] '{}': {}".format(title, w))
        notes.append("[이유] '{}': {} / 계기: {} / 연결 일정: {}".format(
            title, relevance, next_week, ", ".join(ev["label"] for ev in evs) or "없음"))
        issues.append({"title": title, "summary": summary, "src_all": src,
                       "sources": pick_sources(src, recent), "events": evs})

    if len(issues) > MAX_ISSUES:
        for it in issues[MAX_ISSUES:]:
            notes.append("[순위 밖] '{}': 검사는 통과했지만 {}개를 넘어 뺐어요".format(it["title"], MAX_ISSUES))
        issues = issues[:MAX_ISSUES]
    notes += similar_issue_notes(issues)
    return issues, notes


# ---------- 6. issues.json 만들기 ----------

def build_issues_json(issues, recent, start, end):
    kst = timezone(timedelta(hours=9))
    out = []
    for rank, it in enumerate(issues, start=1):
        labels = []
        for ev in it["events"]:
            if ev["label"] not in labels:
                labels.append(ev["label"])
        out.append({
            "rank": rank,
            "title": it["title"],
            "summary": it["summary"],
            "related_events": labels,
            "sources": [{"title": recent[k - 1]["title"], "url": recent[k - 1]["link"]}
                        for k in it["sources"]],
        })
    return {
        "week": "{} ~ {}".format(start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")),
        "generated_at": datetime.now(kst).replace(microsecond=0).isoformat(),
        "label": "AI 예측",
        "issues": out,
    }


# ---------- 7. 실행 ----------

def main():
    articles = parse_articles(fetch_feed(FEED_URL))
    limit = now_utc() - timedelta(days=DAYS)
    in_window = [a for a in articles if a["pub"] >= limit]
    in_window.sort(key=lambda a: a["pub"], reverse=True)
    if not in_window:
        print("최근 {}일 안의 기사가 하나도 없어요. 피드가 멈춘 것 같아요.".format(DAYS))
        return
    recent = sample_by_day(in_window)
    age_h, report = feed_report(in_window, recent)
    start, end = get_week_range()
    events, schedule_notes = load_schedule(start, end)
    print(report)
    print("대상 주간: {} ~ {}".format(fmt_day(start), fmt_day(end)))
    print("\n".join(schedule_notes))

    if "--check" in sys.argv:
        return
    if age_h > MAX_FEED_AGE_HOURS and os.environ.get("FORCE") != "1":
        print("\n멈춤: 피드의 가장 최근 기사가 {:.0f}시간 전이에요. 낡은 재료로 만들지 않습니다.".format(age_h))
        print("(그래도 돌리려면 FORCE=1 을 넣고 실행)")
        return

    usage_note = "AI 호출 없음(저장된 답 사용)"
    # 시험할 때는 AI_OUTPUT_FILE=파일경로 로, 저장해 둔 AI 답을 다시 쓸 수 있어요. (API 비용 없음)
    if os.environ.get("AI_OUTPUT_FILE"):
        raw = Path(os.environ["AI_OUTPUT_FILE"]).read_text(encoding="utf-8")
    else:
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            print("API 키가 없어요. 터미널에서 먼저 아래처럼 입력하세요:")
            print('  맥:     export OPENAI_API_KEY="발급받은_키"')
            print('  윈도우: $env:OPENAI_API_KEY="발급받은_키"')
            return
        print("AI에게 질문하는 중... (1~2분 걸릴 수 있어요)")
        raw, usage = ask_ai(build_prompt(recent, events, start, end), api_key)
        usage_note = usage_text(usage)
        print(usage_note)
        RAW_FILE.write_text(raw, encoding="utf-8")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        print("AI 답이 JSON 형식이 아니에요. {} 을 열어 확인하세요.".format(RAW_FILE.name))
        return

    issues, notes = validate(data, recent, events, start, end)

    with open(NOTES_FILE, "w", encoding="utf-8") as f:
        f.write("[검수 메모] 웹페이지에는 나가지 않는 팀장 확인용 파일입니다.\n\n")
        f.write(report + "\n")
        f.write("대상 주간: {} ~ {}\n".format(fmt_day(start), fmt_day(end)))
        f.write("\n".join(schedule_notes) + "\n")
        f.write(usage_note + "\n\n")
        f.write("\n".join(notes) if notes else "코드가 찾은 문제는 없습니다. (그래도 직접 읽어 보세요)")
        f.write("\n\n직함, 인물 발언, 맥락은 코드가 검사하지 못합니다. 근거 링크를 눌러 확인하세요.\n")

    if len(issues) < MIN_ISSUES and os.environ.get("FORCE") != "1":
        print("\n검사를 통과한 이슈가 {}개뿐이라(최소 {}개) issues.json 을 바꾸지 않았어요.".format(len(issues), MIN_ISSUES))
        print("{} 를 열어 무엇이 빠졌는지 확인하세요.".format(NOTES_FILE.name))
        return

    DATA_DIR.mkdir(exist_ok=True)
    result = build_issues_json(issues, recent, start, end)
    ISSUES_FILE.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("\n이슈 {}개를 {} 에 저장했어요. 검수 메모 {}건은 {} 에 있어요.".format(
        len(issues), ISSUES_FILE, len(notes), NOTES_FILE.name))


if __name__ == "__main__":
    main()
