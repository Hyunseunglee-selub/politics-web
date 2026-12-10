import json
import unittest

from collector.kasi import KasiClient, KasiError, locdate, parse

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


if __name__ == "__main__":
    unittest.main()
