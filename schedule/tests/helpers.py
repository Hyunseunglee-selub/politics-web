import json
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def sample(name: str) -> dict:
    return dict(json.loads((FIXTURES / "sample_rows.json").read_text(encoding="utf-8"))[name])


def payload(code: str, rows: list[dict], total: int | None = None) -> dict:
    """국회 API 정상 응답 모양을 만듭니다."""
    return {code: [
        {"head": [{"list_total_count": len(rows) if total is None else total},
                  {"RESULT": {"CODE": "INFO-000", "MESSAGE": "정상 처리되었습니다."}}]},
        {"row": rows},
    ]}


class FakeClient:
    """네트워크 없이 정해진 응답을 돌려주는 가짜 클라이언트.

    responses: (API 코드, 요청값 dict) → 전체 행 목록 을 돌려주는 함수
    """

    def __init__(self, responses):
        self.responses = responses
        self.calls = []
        self.request_count = 0

    def get_page(self, code, params, page=1, size=1000):
        self.calls.append((code, dict(params), page))
        self.request_count += 1
        rows = self.responses(code, params)
        return len(rows), rows[(page - 1) * size: page * size]
