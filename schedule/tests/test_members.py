import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from collector.export import export
from collector.members import committees_of, fetch, fill, host_members, related_committees

MEMBERS = [
    {"name": "강경숙", "party": "조국혁신당", "committees": ["교육위원회", "예산결산특별위원회"]},
    {"name": "남인순", "party": "더불어민주당", "committees": ["보건복지위원회", "특별위원회"]},
    {"name": "박지원", "party": "더불어민주당", "committees": ["정보위원회"]},
    {"name": "박지원", "party": "국민의힘", "committees": ["국방위원회"]},
]


class MembersTest(unittest.TestCase):
    def test_committees_of(self):
        self.assertEqual(committees_of("교육위원회, 예산결산특별위원회, 연금개혁 특별위원회,"
                                       " 순직 해병 국정조사특별위원회"),
                         ["교육위원회", "예산결산특별위원회", "특별위원회"])
        self.assertEqual(committees_of("연금개혁 특별위원회, 예산결산특별위원회, 국방위원회"),
                         ["국방위원회", "예산결산특별위원회", "특별위원회"])
        self.assertEqual(committees_of(""), [])

    def test_host_members(self):
        self.assertEqual(host_members("강경숙 의원(조국혁신당) 외"), [("강경숙", "조국혁신당")])
        self.assertEqual(host_members("황운하·신장식 의원실, 초록우산"), [("황운하", ""), ("신장식", "")])
        self.assertEqual(host_members("박해철·김태년 의원실 등"), [("박해철", ""), ("김태년", "")])
        self.assertEqual(host_members("국회입법조사처, 한국ESG학회"), [])
        self.assertEqual(host_members(""), [])

    def test_related_committees(self):
        self.assertEqual(related_committees("강경숙·남인순 의원실, 서울특별시", MEMBERS),
                         ["교육위원회", "예산결산특별위원회", "보건복지위원회", "특별위원회"])
        # 같은 이름은 정당으로 고르고, 정당이 없으면 건너뜀
        self.assertEqual(related_committees("박지원 의원(국민의힘)", MEMBERS), ["국방위원회"])
        self.assertEqual(related_committees("박지원 의원실", MEMBERS), [])
        # 의원 목록에 없는 이름
        self.assertEqual(related_committees("홍길동 의원실", MEMBERS), [])

    def test_fill_current_and_past(self):
        events = [
            {"id": "a", "type": "세미나", "date": "2026-12-10", "host": "남인순 의원실", "related_committees": []},
            {"id": "b", "type": "기자회견", "date": "2026-11-01", "host": "남인순 의원(더불어민주당)",
             "related_committees": []},
            {"id": "c", "type": "위원회", "date": "2026-12-10", "host": "남인순 의원실", "related_committees": []},
        ]
        previous = [{"id": "b", "related_committees": ["국방위원회"]}]
        fill(events, MEMBERS, previous, "2026-11-23")
        self.assertEqual(events[0]["related_committees"], ["보건복지위원회", "특별위원회"])
        self.assertEqual(events[1]["related_committees"], ["국방위원회"])  # 지난 일정은 지난번 값
        self.assertEqual(events[2]["related_committees"], [])  # 위원회는 채우지 않음

    def test_fill_without_members_keeps_previous(self):
        events = [{"id": "a", "type": "세미나", "date": "2026-12-10", "host": "남인순 의원실",
                   "related_committees": []}]
        fill(events, [], [{"id": "a", "related_committees": ["보건복지위원회"]}], "2026-11-23")
        self.assertEqual(events[0]["related_committees"], ["보건복지위원회"])

    def test_fetch_rejects_short_list(self):
        class Client:
            def get_page(self, code, params, page=1, size=1000):
                return 1, [{"HG_NM": "강경숙", "POLY_NM": "조국혁신당", "CMITS": "교육위원회"}]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "members.json"
            with self.assertRaises(ValueError):
                fetch(Client(), path)
            self.assertFalse(path.exists())

    def test_export_fills_seminar(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "events").mkdir()
            row = {"id": "s1", "source": "seminar", "kind": "세미나", "date": "2026-12-10", "start_time": "10:00",
                   "end_time": None, "time_text": "", "title": "토론회", "committee": "", "location": "",
                   "host": "강경숙 의원실", "description": "", "url": "", "ref": None, "extra": {}}
            (tmp / "events" / "2026-12.json").write_text(json.dumps({"events": [row]}), encoding="utf-8")
            export(tmp / "events", {}, tmp / "out", date(2026, 12, 7), "T1", members=MEMBERS)
            data = json.loads((tmp / "out" / "schedule.json").read_text(encoding="utf-8"))
            self.assertEqual(data["events"][0]["related_committees"], ["교육위원회", "예산결산특별위원회"])


if __name__ == "__main__":
    unittest.main()
