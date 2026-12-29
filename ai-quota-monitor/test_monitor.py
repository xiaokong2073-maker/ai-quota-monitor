import json
import os
import smtplib
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from pathlib import Path

import monitor
import qq_mail_notify as mail

def post(i, text):
    return {"id": str(i), "text": text, "date": "Mon, 28 Dec 2026 23:03:00 GMT"}

class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)/"state.json"
        self.posts = {"thsottiaux": [post(1, "We will reset again tomorrow.")],
                      "_mohansolo": [post(2, "Resetting Gemini quota for everyone!")]}
        self.sent = []

    def tearDown(self):
        self.temp.cleanup()

    def fetch(self, handle):
        return self.posts[handle]

    def send(self, subject, body):
        self.sent.append((subject, body))

    def run_scan(self, **kwargs):
        return monitor.scan(self.path, self.fetch, self.send, **kwargs)

    def test_baseline_no_mail(self):
        self.assertEqual(self.run_scan(), (0, 0))
        self.assertEqual(len(self.sent), 0)
        self.assertEqual(monitor.read_state(self.path), {"thsottiaux": {"1"}, "_mohansolo": {"2"}})

    def test_both_providers_dedup(self):
        self.run_scan()
        self.posts["thsottiaux"] += [post(3, "We will reset again tomorrow.")]
        self.posts["_mohansolo"] += [post(4, "Resetting Gemini quota again for everyone!"), post(4, "Resetting Gemini quota again")]
        self.assertEqual(self.run_scan(), (2, 0))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("https://x.com/thsottiaux/status/3", self.sent[0][1])
        self.assertIn("https://x.com/_mohansolo/status/4", self.sent[0][1])
        self.assertIn("2026-12-29 07:03:00", self.sent[0][1])
        self.assertEqual(self.run_scan(), (0, 0))
        self.assertEqual(len(self.sent), 1)

    def test_delivery_failure_preserves_state(self):
        self.run_scan()
        before = self.path.read_bytes()
        self.posts["thsottiaux"] += [post(5, "We will reset again tomorrow.")]
        def fail(*args):
            raise smtplib.SMTPException("mock")
        with self.assertRaises(smtplib.SMTPException):
            monitor.scan(self.path, self.fetch, fail)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.run_scan(), (1, 0))

    def test_source_independent_checkpoint(self):
        self.run_scan()
        self.posts["thsottiaux"] += [post(5, "We will reset again tomorrow.")]
        def partial(handle):
            if handle == "_mohansolo":
                raise ValueError("mock")
            return self.fetch(handle)
        self.assertEqual(monitor.scan(self.path, partial, self.send), (1, 1))
        self.assertEqual(monitor.read_state(self.path)["_mohansolo"], {"2"})
        self.assertEqual(monitor.read_state(self.path)["thsottiaux"], {"1", "5"})

    def test_all_sources_down(self):
        def fail(_):
            raise ValueError("mock")
        with self.assertRaises(RuntimeError):
            monitor.scan(self.path, fail, self.send)
        self.assertFalse(self.path.exists())

    def test_preview_is_readonly(self):
        self.assertEqual(self.run_scan(preview=True), (2, 0))
        self.assertFalse(self.path.exists())
        self.assertEqual(self.sent, [])

    def test_filter(self):
        for value in ("We will reset again tomorrow", "Resetting Gemini quota for everyone",
                      "Plus reset got a bit stuck, but done now", "Weekly quota increased",
                      "Back to 100%"):
            self.assertTrue(monitor.is_signal(value),value)
        for value in ("How to reset your password today", "Happy holidays!", "A new model was released"):
            self.assertFalse(monitor.is_signal(value),value)

    def test_smtp_transport(self):
        with patch.dict(os.environ, {"QQ_MAIL_ADDRESS":"123456@qq.com","QQ_MAIL_AUTH_CODE":"fake-code"}, clear=True), patch.object(mail.smtplib, "SMTP_SSL") as client:
            smtp = client.return_value.__enter__.return_value
            smtp.send_message.return_value = {}
            mail.send_mail("测试", "中文正文")
            self.assertEqual(client.call_args.args, ("smtp.qq.com", 465))
            smtp.login.assert_called_once_with("123456@qq.com", "fake-code")
            msg = smtp.send_message.call_args.args[0]
            self.assertEqual(msg["To"], "123456@qq.com")
            self.assertNotIn("fake-code", msg.as_string())

    def test_timeline_filters_other_author(self):
        payload = {"results": [
            {"id":"11","author":{"screen_name":"thsottiaux"},"text":"Quota reset!",
             "created_at":"2026-12-29T00:58:00Z"},
            {"id":"12","author":{"screen_name":"another"},"text":"We will reset again tomorrow"}
        ]}
        response = MagicMock()
        response.__enter__.return_value.read.return_value=json.dumps(payload).encode()
        with patch("monitor.urllib.request.urlopen", return_value=response) as request:
            posts=monitor.fetch_timeline("thsottiaux")
        self.assertEqual(len(posts),1)
        self.assertEqual(posts[0]["id"],"11")
        self.assertIn("with_replies=1",request.call_args.args[0].full_url)

if __name__ == "__main__":
    unittest.main()
