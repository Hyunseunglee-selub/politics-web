"""수집 데이터 확인용 화면을 이 컴퓨터에서만 띄우는 작은 웹서버.

    python -m collector view

브라우저는 보안 때문에 웹페이지가 내 컴퓨터 파일을 직접 읽지 못하게 막습니다.
그래서 이 서버가 중간에서 파일을 전달합니다.
    http://localhost:8000/            → viewer/index.html (화면)
    http://localhost:8000/data/...    → data/ 폴더 (수집 결과)
127.0.0.1에만 열리므로 같은 컴퓨터 밖에서는 접속할 수 없습니다.
"""

from __future__ import annotations

import posixpath
import urllib.parse
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VIEWER_DIR = Path(__file__).resolve().parent.parent / "viewer"
HOST = "127.0.0.1"


class ViewerHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, data_dir: Path, viewer_dir: Path, **kwargs):
        self.data_dir = data_dir
        self.viewer_dir = viewer_dir
        super().__init__(*args, directory=str(viewer_dir), **kwargs)

    def translate_path(self, path: str) -> str:
        path = urllib.parse.unquote(path.split("?", 1)[0].split("#", 1)[0])
        # '..' 같은 경로 조각은 버려서 지정한 폴더 밖 파일은 열 수 없게 합니다.
        parts = [p for p in posixpath.normpath(path).split("/") if p not in ("", ".", "..")]
        if parts and parts[0] == "data":
            return str(self.data_dir.joinpath(*parts[1:]))
        return str(self.viewer_dir.joinpath(*parts))

    def end_headers(self) -> None:
        # 수집기를 다시 돌린 뒤 새로고침하면 바로 새 데이터가 보이도록 캐시를 끕니다.
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, format: str, *args) -> None:  # 요청마다 찍히는 기록은 생략
        pass


def make_server(data_dir: Path, port: int, viewer_dir: Path = VIEWER_DIR, tries: int = 10) -> ThreadingHTTPServer:
    """지정한 포트가 사용 중이면 다음 번호를 차례로 시도합니다."""
    handler = partial(ViewerHandler, data_dir=data_dir.resolve(), viewer_dir=viewer_dir)
    last_error: OSError | None = None
    for candidate in range(port, port + tries):
        try:
            return ThreadingHTTPServer((HOST, candidate), handler)
        except OSError as error:
            last_error = error
    raise OSError(f"포트 {port}~{port + tries - 1}을 모두 사용할 수 없습니다: {last_error}")


def serve(data_dir: Path, port: int = 8000, open_browser: bool = True) -> int:
    if not (data_dir / "events" / "index.json").exists():
        print(f"{data_dir}/events/index.json이 없습니다. 먼저 update나 backfill을 실행해 주세요.")
        return 2
    server = make_server(data_dir, port)
    url = f"http://localhost:{server.server_address[1]}/"
    print(f"확인용 화면: {url}")
    print("끝내려면 이 창에서 Ctrl + C를 누르세요.")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n화면 서버를 껐습니다.")
    finally:
        server.server_close()
    return 0
