import json
import tempfile
import unittest
import urllib.parse
from pathlib import Path

from collector.kasi import KasiClient, KasiError, fetch_daily, load, locdate, parse

OK = {"response": {"header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."},
                   "body": {"items": {"item": {"locdate": 20260217, "dateName": "설날", "isHoliday": "Y"}},
                            "totalCount": 1}}}
EMPTY = {"response": {"header": {"resultCode": "00"}, "body": {"items": "", "totalCount": 0}}}
KEY_ERROR = (b"<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg>"
             b"<returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg>"
             b"<returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>")


class KasiTest(unittest.TestCase):
    def test_parse_json(self):
        items = parse(json.dumps(OK).encode())
        self.assertEqual(items[0]["dateName"], "설날")
        self.assertEqual(locdate(items[0]), "2026-02-17")
        self.assertEqual(parse(json.dumps(EMPTY).encode()), [])

    def test_key_error_without_key_in_message(self):
        seen = []

        def opener(url, timeout):
            seen.append(url)
            return KEY_ERROR

        client = KasiClient("SECRET-KEY", opener=opener, sleep=lambda s: None)
        with self.assertRaises(KasiError) as ctx:
            client.items("SpcdeInfoService", "getRestDeInfo", solYear=2026, solMonth="02")
        self.assertIn("SERVICE_KEY_IS_NOT_REGISTERED_ERROR", str(ctx.exception))
        self.assertNotIn("SECRET-KEY", str(ctx.exception))
        self.assertIn("SECRET-KEY", seen[0])  # 요청에는 키가 들어갑니다

    def test_empty_key(self):
        with self.assertRaises(KasiError):
            KasiClient("")


def fake_api(fail_holidays=False):
    """특일·음양력 API 흉내. 요청 주소를 보고 알맞은 응답을 돌려줍니다."""
    calls = []

    def ok(items):
        return json.dumps({"response": {"header": {"resultCode": "00"},
                                         "body": {"items": {"item": items} if items else ""}}}).encode()

    def opener(url, timeout):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        op = urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1]
        calls.append(op)
        y, m = q.get("solYear") or q.get("lunYear"), q.get("solMonth")
        if op == "getRestDeInfo":
            if fail_holidays:
                return KEY_ERROR
            return ok([{"locdate": int(f"{y}0101"), "dateName": "1월1일", "isHoliday": "Y"}] if m == "01" else [])
        if op == "getSolCalInfo":
            return ok([{"solYear": y, "solMonth": "06", "solDay": "19", "lunLeapmonth": "평"}])
        if op == "get24DivisionsInfo":
            return ok([{"locdate": int(f"{y}1222"), "dateName": "동지"}] if m == "12" else [])
        return ok([])

    return opener, calls


class FetchDailyTest(unittest.TestCase):
    def test_fetch_once_a_day_and_keep_old_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kasi.json"
            opener, calls = fake_api()
            client = KasiClient("K", opener=opener, sleep=lambda s: None)
            r = fetch_daily(client, path, [2026], ["음력 5월 5일", "동지"], "2026-12-10")
            self.assertTrue(r["fetched"])
            self.assertEqual(r["problems"], [])
            doc = load(path)
            self.assertEqual(doc["holidays"]["2026"], [{"date": "2026-01-01", "name": "1월1일"}])
            self.assertEqual(doc["year_dates"], {"음력 5월 5일": {"2026": "2026-06-19"}, "동지": {"2026": "2026-12-22"}})
            n = len(calls)
            self.assertFalse(fetch_daily(client, path, [2026], ["음력 5월 5일"], "2026-12-10")["fetched"])
            self.assertEqual(len(calls), n)  # 같은 날은 다시 받지 않음
            # 다음 날 공휴일 받기가 실패하면 지난번 공휴일을 그대로 둡니다.
            opener, _ = fake_api(fail_holidays=True)
            client = KasiClient("K", opener=opener, sleep=lambda s: None)
            r = fetch_daily(client, path, [2026], ["음력 5월 5일"], "2026-12-11")
            self.assertEqual(len(r["problems"]), 1)
            self.assertEqual(load(path)["holidays"]["2026"], [{"date": "2026-01-01", "name": "1월1일"}])


if __name__ == "__main__":
    unittest.main()
