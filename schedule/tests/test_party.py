import tempfile
import unittest
from pathlib import Path

from collector.export import FIELDS
from collector.party import (_event_date, _parse_line, _role_of, attachment_urls, download_missing,
                             load_all, party_events)

FIXTURE = Path(__file__).parent / "fixtures" / "party_2026-11-16.xlsx"


class PartyEventsTest(unittest.TestCase):
    def setUp(self):
        self.events = party_events(FIXTURE.read_bytes(), "2026-11-16")

    def test_only_two_parties_leaders(self):
        self.assertEqual({e["subtype"] for e in self.events}, {"국민의힘", "더불어민주당"})
        # 정책위의장·사무총장 일정, 조국혁신당은 들어가지 않음
        self.assertFalse(any("예산결산기금심사소위원회" in e["title"] for e in self.events))

    def test_assembly_meetings_dropped(self):
        titles = [e["title"] for e in self.events]
        self.assertNotIn("교육위원회 전체회의", titles)
        self.assertNotIn("국회운영위원회 전체회의", titles)

    def test_merge_same_event(self):
        merged = [e for e in self.events if e["title"] == "현장 최고위원회의"]
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["attendees"], ["당대표", "원내대표"])
        self.assertEqual(merged[0]["subtype"], "국민의힘")

    def test_angle_brackets_kept_and_live_mark_removed(self):
        forum = next(e for e in self.events if e["title"].startswith("김위상 의원 주최"))
        self.assertIn("정책포럼", forum["title"])
        dp = next(e for e in self.events if e["subtype"] == "더불어민주당" and e["title"] == "최고위원회의")
        self.assertEqual(dp["location"], "국회 본관 당대표회의실")

    def test_format(self):
        for e in self.events:
            self.assertEqual(list(e), FIELDS)
            self.assertNotIn(None, e.values())
            self.assertEqual(e["type"], "정당 주요일정")
            self.assertEqual(e["date"], "2026-11-16")


class HelperTest(unittest.TestCase):
    def test_role(self):
        self.assertEqual(_role_of("장동혁 당대표"), "당대표")
        self.assertEqual(_role_of("홍길동 원내대표 직무대행"), "원내대표 직무대행")
        self.assertIsNone(_role_of("임이자 정책위의장"))
        self.assertIsNone(_role_of("중앙당"))

    def test_parse_line(self):
        self.assertEqual(_parse_line("9:30 최고위원회의/국회 본관(L)"),
                         {"start_time": "09:30", "time_text": "09:30", "title": "최고위원회의", "location": "국회 본관"})
        self.assertEqual(_parse_line("10:30 최고위원회의(L)")["location"], "")

    def test_relative_time_and_meeting_variants(self):
        from collector.party import _ASSEMBLY_MEETING
        self.assertEqual(_parse_line("계속, 단식투쟁 5일차")["time_text"], "계속")
        self.assertEqual(_parse_line("오후 일본 총리 예방")["title"], "일본 총리 예방")
        for title in ("본회의", "본회의(국회 본회의장)", "(미정) 본회의", "교육위원회 전체회의",
                      "국토교통위위원회 예산결산기금심사소위원회"):
            self.assertTrue(_ASSEMBLY_MEETING.search(title), title)
        for title in ("최고위원회의", "더불어민주당 교육특별위원회 발대식", "본회의장 앞 규탄대회"):
            self.assertFalse(_ASSEMBLY_MEETING.search(title), title)

    def test_election_title_uses_known_leader(self):
        leaders = {"국민의힘": {"당대표": "장동혁"}}
        from collector.party import _role_of
        self.assertIsNone(_role_of("장동혁 상임선거대책위원장"))
        self.assertEqual(next(b for b, n in leaders["국민의힘"].items() if n == "장동혁"), "당대표")

    def test_event_date_year_boundary(self):
        self.assertEqual(_event_date((12, 31), "2027-01-02"), "2026-12-31")
        self.assertEqual(_event_date((11, 16), "2026-11-16"), "2026-11-16")
        self.assertEqual(_event_date(None, "2026-11-16"), "2026-11-16")


class DownloadTest(unittest.TestCase):
    def test_only_missing_and_validated(self):
        rows = [{"WRITE_DATE": "2026-11-16", "ATTACH_FILE_URL": "https://www.assembly.go.kr/a"},
                {"WRITE_DATE": "2026-11-17", "ATTACH_FILE_URL": "https://www.assembly.go.kr/b"},
                {"WRITE_DATE": "2026-11-18", "ATTACH_FILE_URL": "https://evil.example/c"}]
        urls = attachment_urls(rows)
        self.assertEqual(sorted(urls), ["2026-11-16", "2026-11-17"])
        calls = []

        def opener(url):
            calls.append(url)
            return FIXTURE.read_bytes() if url.endswith("/a") else b"<html>error</html>"

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            result = download_missing(urls, folder, opener)
            self.assertEqual(result["downloaded"], ["2026-11-16"])
            self.assertEqual([f["date"] for f in result["failed"]], ["2026-11-17"])
            again = download_missing(urls, folder, opener)
            self.assertEqual(again["downloaded"], [])
            self.assertEqual(len(calls), 3)  # 이미 받은 날은 다시 요청하지 않음
            self.assertTrue(load_all(folder))


if __name__ == "__main__":
    unittest.main()
