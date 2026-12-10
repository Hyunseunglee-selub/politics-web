# 저장소의 문서를 노션 페이지 하나에 그대로 옮겨 적는 스크립트입니다.
# 위치: politics-web/docs/sync_notion.py
#
# 원본은 항상 저장소 파일이에요. 노션은 "보여 주는 곳"이라서, 노션에서 직접 고친 내용은
# 다음 실행 때 지워집니다. 고칠 일이 있으면 아래 파일을 고쳐서 push 하세요.
#
#   1. 프로젝트 개요   ← docs/OVERVIEW.md
#   2. 구조와 규칙     ← CLAUDE.md  (AI가 읽는 단일 원본)
#   3. 진행 기록       ← docs/HISTORY.md + 최근 커밋 목록(자동)
#   4. 앞으로 할 일    ← docs/TODO.md
#
# 필요한 비밀값(GitHub Secrets): NOTION_TOKEN, NOTION_PAGE_ID
# 비밀값처럼 보이는 글자가 문서에 섞여 있으면 노션에 올리지 않고 멈춥니다.

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

NOTION_VERSION = "2022-06-28"
API = "https://api.notion.com/v1"
KST = timezone(timedelta(hours=9))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SECTIONS = [
    ("1. 프로젝트 개요", "docs/OVERVIEW.md"),
    ("2. 구조와 규칙 (CLAUDE.md)", "CLAUDE.md"),
    ("3. 진행 기록", "docs/HISTORY.md"),
    ("4. 앞으로 할 일", "docs/TODO.md"),
]
COMMIT_COUNT = 20

# ---------------------------------------------------------------- 비밀값 검사
SECRET_PATTERNS = [
    ("OpenAI 키", r"sk-(?:proj-)?[A-Za-z0-9_\-]{20,}"),
    ("GitHub 토큰", r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"),
    ("노션 토큰", r"\b(?:ntn|secret)_[A-Za-z0-9]{30,}"),
    ("Anthropic 키", r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    ("AWS 키", r"\bAKIA[0-9A-Z]{16}\b"),
    ("Slack 토큰", r"\bxox[abposr]-[A-Za-z0-9\-]{10,}"),
    ("개인 키", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ("키=값 형태", r"(?i)(?:api[_-]?key|access[_-]?token|secret|password|passwd|인증키)\s*[:=]\s*[\"']?[A-Za-z0-9_\-]{16,}"),
]


def check_secrets(name, text):
    """비밀값처럼 보이면 어디인지만 알려 주고(값은 안 보여 줌) 멈춥니다."""
    found = []
    real_values = [v for v in (os.environ.get("NOTION_TOKEN"), os.environ.get("OPENAI_API_KEY")) if v and len(v) > 8]
    for no, line in enumerate(text.splitlines(), 1):
        for label, pat in SECRET_PATTERNS:
            if re.search(pat, line):
                found.append("{} {}번째 줄: {}처럼 보이는 글자".format(name, no, label))
        for v in real_values:
            if v in line:
                found.append("{} {}번째 줄: 실제 비밀값과 같은 글자".format(name, no))
    return found


# ---------------------------------------------------------------- 마크다운 → 노션 블록
CODE_LANGS = {"python", "javascript", "json", "yaml", "bash", "shell", "html", "css",
              "markdown", "powershell", "sql", "typescript", "plain text"}
INLINE = re.compile(r"\*\*(.+?)\*\*|`([^`]+)`|\[([^\]]+)\]\((https?://[^)\s]+)\)")


def rich(text):
    """**굵게**, `코드`, [링크](주소) 만 알아듣는 간단한 변환기."""
    out, pos = [], 0

    def add(s, **ann):
        link = ann.pop("link", None)
        for i in range(0, len(s), 1900):  # 노션은 한 조각에 2000자까지
            t = {"type": "text", "text": {"content": s[i:i + 1900]}}
            if link:
                t["text"]["link"] = {"url": link}
            if ann:
                t["annotations"] = ann
            out.append(t)

    for m in INLINE.finditer(text):
        if m.start() > pos:
            add(text[pos:m.start()])
        if m.group(1) is not None:
            add(m.group(1), bold=True)
        elif m.group(2) is not None:
            add(m.group(2), code=True)
        else:
            add(m.group(3), link=m.group(4))
        pos = m.end()
    if pos < len(text):
        add(text[pos:])
    return out[:100]


def block(kind, text, **extra):
    body = {"rich_text": rich(text)}
    body.update(extra)
    return {"object": "block", "type": kind, kind: body}


def table_block(rows):
    rows = [r for r in rows if not re.fullmatch(r"\s*\|?[\s:\-|]+\|?\s*", r)]  # 구분선(| --- |) 빼기
    cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
    width = max(len(c) for c in cells)
    children = []
    for c in cells[:100]:
        c = c + [""] * (width - len(c))
        children.append({"object": "block", "type": "table_row",
                         "table_row": {"cells": [rich(x) for x in c]}})
    return {"object": "block", "type": "table",
            "table": {"table_width": width, "has_column_header": True,
                      "has_row_header": False, "children": children}}


def md_to_blocks(md, shift=1):
    """shift: 제목 단계를 몇 칸 내릴지 (섹션 제목이 맨 위 단계를 쓰기 때문)."""
    blocks, lines, i = [], md.splitlines(), 0
    para = []

    def flush():
        if para:
            blocks.append(block("paragraph", " ".join(para)))
            para.clear()

    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if s.startswith("```"):
            flush()
            lang = s[3:].strip().lower() or "plain text"
            if lang not in CODE_LANGS:
                lang = "plain text"
            code = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            blocks.append(block("code", "\n".join(code), language=lang))
            # 코드 안의 **, ` 는 그대로 두기
            blocks[-1]["code"]["rich_text"] = [
                {"type": "text", "text": {"content": "\n".join(code)[k:k + 1900]}}
                for k in range(0, max(1, len("\n".join(code))), 1900)]
        elif s.startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i])
                i += 1
            blocks.append(table_block(rows))
            continue
        elif not s:
            flush()
        elif re.match(r"^#{1,6}\s", s):
            flush()
            level = min(3, len(s) - len(s.lstrip("#")) + shift)
            blocks.append(block("heading_{}".format(level), s.lstrip("#").strip()))
        elif re.match(r"^(-{3,}|\*{3,})$", s):
            flush()
            blocks.append({"object": "block", "type": "divider", "divider": {}})
        elif re.match(r"^- \[( |x|X)\]\s", s):
            flush()
            blocks.append(block("to_do", s[6:], checked=s[3] in "xX"))
        elif re.match(r"^[-*+]\s", s):
            flush()
            blocks.append(block("bulleted_list_item", s[2:]))
        elif re.match(r"^\d+[.)]\s", s):
            flush()
            blocks.append(block("numbered_list_item", re.sub(r"^\d+[.)]\s", "", s)))
        elif s.startswith(">"):
            flush()
            blocks.append(block("quote", s.lstrip("> ")))
        else:
            para.append(s)
        i += 1
    flush()
    return blocks


# ---------------------------------------------------------------- 노션 API
def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(5):
        req = urllib.request.Request(API + path, data=data, method=method, headers={
            "Authorization": "Bearer " + os.environ["NOTION_TOKEN"],
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                time.sleep(0.35)  # 노션은 1초에 3번 정도까지만 받아요
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")
            if e.code in (429, 500, 502, 503, 504) and attempt < 4:
                time.sleep(2 ** attempt)
                continue
            hint = {401: "NOTION_TOKEN이 틀렸어요.",
                    404: "페이지를 못 찾았어요. NOTION_PAGE_ID가 맞는지, 그 페이지에 통합(연결)을 추가했는지 확인하세요."}
            sys.exit("노션 오류 {} {}\n{}\n{}".format(e.code, path, hint.get(e.code, ""), msg[:500]))


def page_id(raw):
    raw = raw.strip().split("?")[0].split("#")[0].rstrip("/")
    m = re.findall(r"(?<![0-9a-fA-F])[0-9a-fA-F]{32}$", raw)  # 주소 끝의 32자리
    if not m:
        m = [u.replace("-", "") for u in re.findall(
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", raw)]
    if not m:
        sys.exit("NOTION_PAGE_ID에서 32자리 페이지 ID를 찾지 못했어요. 노션 페이지 주소를 통째로 넣어도 돼요.")
    return m[-1]


def clear_page(pid):
    ids, cursor = [], None
    while True:
        q = "?page_size=100" + ("&start_cursor=" + cursor if cursor else "")
        res = call("GET", "/blocks/{}/children{}".format(pid, q))
        ids += [b["id"] for b in res.get("results", []) if b.get("type") not in ("child_page", "child_database")]
        if not res.get("has_more"):
            break
        cursor = res["next_cursor"]
    for bid in ids:
        call("DELETE", "/blocks/" + bid)
    return len(ids)


def append(pid, blocks):
    for k in range(0, len(blocks), 90):
        call("PATCH", "/blocks/{}/children".format(pid), {"children": blocks[k:k + 90]})


# ---------------------------------------------------------------- 커밋 목록
def recent_commits():
    try:
        out = subprocess.run(
            ["git", "log", "-n", "60", "--date=format:%Y-%m-%d", "--pretty=%h\t%ad\t%an\t%s"],
            cwd=ROOT, capture_output=True, text=True, check=True).stdout
    except Exception:
        return []
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    rows = []
    for line in out.splitlines():
        h, d, who, msg = (line.split("\t") + ["", "", "", ""])[:4]
        if "[bot]" in who or "자동 갱신" in msg:  # 매시간 데이터 갱신 같은 자동 커밋은 빼요
            continue
        link = " ([{}](https://github.com/{}/commit/{}))".format(h, repo, h) if repo else ""
        rows.append("- {} · {} · {}{}".format(d, who, msg, link))
        if len(rows) >= COMMIT_COUNT:
            break
    return rows


# ---------------------------------------------------------------- 실행
def main():
    for key in ("NOTION_TOKEN", "NOTION_PAGE_ID"):
        if not os.environ.get(key):
            sys.exit("{} 비밀값이 없어요. GitHub 저장소 Settings > Secrets and variables > Actions 에 등록하세요.".format(key))

    texts, problems = {}, []
    for _, path in SECTIONS:
        full = os.path.join(ROOT, path)
        text = open(full, encoding="utf-8").read() if os.path.exists(full) else "(아직 {} 파일이 없어요)".format(path)
        texts[path] = text
        problems += check_secrets(path, text)
    commits = recent_commits()
    problems += check_secrets("최근 커밋 목록", "\n".join(commits))
    if problems:
        print("비밀값처럼 보이는 글자가 있어 노션에 올리지 않았어요. 아래 위치를 확인해 지우고 다시 push 하세요.")
        print("\n".join(problems))
        sys.exit(1)

    now = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    sha = os.environ.get("GITHUB_SHA", "")[:7]
    note = ("이 페이지는 GitHub 저장소에서 자동으로 만들어져요 (마지막 갱신 {} KST{}). "
            "여기서 고치면 다음 갱신 때 지워지니 저장소 파일을 고쳐 주세요. "
            "AI에게 프로젝트를 알려 줄 때는 저장소의 CLAUDE.md를 읽게 하세요.").format(
                now, ", 커밋 {}".format(sha) if sha else "")
    blocks = [{"object": "block", "type": "callout",
               "callout": {"rich_text": rich(note), "icon": {"type": "emoji", "emoji": "🤖"}}}]
    if repo:
        blocks.append(block("paragraph", "저장소: [{0}](https://github.com/{0})".format(repo)))

    for title, path in SECTIONS:
        blocks.append({"object": "block", "type": "divider", "divider": {}})
        blocks.append(block("heading_1", title))
        body = texts[path]
        if path == "CLAUDE.md":  # 맨 위 '# 제목' 한 줄은 섹션 제목과 겹치니 빼요
            body = re.sub(r"\A#\s.*\n", "", body)
        blocks += md_to_blocks(body)
        if path == "docs/HISTORY.md" and commits:
            blocks.append(block("heading_2", "최근 커밋 (자동)"))
            blocks += md_to_blocks("\n".join(commits))

    if os.environ.get("DRY_RUN"):
        print(json.dumps(blocks, ensure_ascii=False, indent=1)[:3000])
        print("블록 {}개 (DRY_RUN이라 노션에 올리지 않음)".format(len(blocks)))
        return

    pid = page_id(os.environ["NOTION_PAGE_ID"])
    removed = clear_page(pid)
    append(pid, blocks)
    print("노션 갱신 완료: 옛 블록 {}개 지우고 새 블록 {}개 올림".format(removed, len(blocks)))


if __name__ == "__main__":
    main()
