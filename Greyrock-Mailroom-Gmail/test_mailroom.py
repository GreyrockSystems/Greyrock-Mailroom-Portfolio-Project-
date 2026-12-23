"""Exercises parsing, templates, campaign controls and API payloads without sending email."""

import csv
import io
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import mailroom as m


class CampaignTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        home = Path(self.tmp.name)
        paths = patch.multiple(m, HOME=home, DB=home / "test.db")
        paths.start()
        self.addCleanup(paths.stop)
        self.block = patch(
            "mailroom.delivery.smtplib.SMTP_SSL",
            side_effect=AssertionError("Unexpected network"),
        )
        self.network = self.block.start()
        self.addCleanup(self.block.stop)
        pace = patch("mailroom.STEP_TIME", 0)
        pace.start()
        self.addCleanup(pace.stop)
        m.init()
        self.cfg = dict(
            m.BASE,
            sender="testing.account@gmail.com",
            address="Demo address",
        )

    def tearDown(self):
        self.wait()
        self.network.assert_not_called()

    def wait(self):
        start = time.monotonic()
        while m.ACTIVE is not None:
            time.sleep(0.01)
            if time.monotonic() - start > 10:
                self.fail("Worker did not finish")
        jobs = m.history()["jobs"]
        return jobs[0] if jobs else {}

    def request(self, n=1, kind="live"):
        rows = [
            dict(
                email=f"p{i}@greyrock-demo.company",
                company=f"Business {i}",
                first_name="Tom",
                skip=False,
            )
            for i in range(n)
        ]
        d = dict(
            rows=rows,
            config=self.cfg,
            kind=kind,
            key="aaaabbbbccccdddd",
            consent=True,
            confirm="SEND " + str(n),
        )
        d.update(token=m.api("check", d)["token"])
        return d

    def test_domain_matching(self):
        data = m.parse(
            "Email Address,Company Name,First Name\r\nx@sub.lakeside.co.uk,Lakeside Ltd,Ali\r\nsales@lakeside.co.uk,,Ben\r\nabc@canyonplumbing.com,,\r\nno@personal-hvac.com,,"
        )
        rows = data["rows"]
        self.assertEqual(
            [r["company"] for r in rows],
            ["Lakeside Ltd", "Lakeside Ltd", "Canyon Plumbing", "Personal HVAC"],
        )
        self.assertEqual(rows[1]["source"], "Matched")

    def test_providers_and_exceptions(self):
        for domain in [
            "gmail.com",
            "yahoo.com",
            "live.com",
            "hotmail.co.uk",
            "outlook.com",
        ]:
            self.assertEqual(m.business("a@" + domain), "")
        self.assertEqual(m.registry("a.acme.co.uk"), "acme.co.uk")
        self.assertEqual(m.registry("x.y.github.io"), "y.github.io")
        self.assertEqual(m.registry("x.city.kawasaki.jp"), "city.kawasaki.jp")

    def test_bulk_paste(self):
        self.assertEqual(
            len(m.parse("one@acme.com,other@service.co.uk\nTHREE@acme.com")["rows"]), 3
        )

    def test_conflict(self):
        data = m.parse("email,company\na@acme.com,AA\nb@acme.com,BB\nc@acme.com,")
        self.assertFalse(data["rows"][-1]["company"])

    def test_consent_exclusion_precedes_duplicates(self):
        data = m.parse(
            "email,consent,unsubscribed\na@acme.com,yes,no\nb@acme.com,yes,no\nB@acme.com,yes,yes\nc@acme.com,no,no\nd@acme.com,,no"
        )
        self.assertEqual([r["email"] for r in data["rows"]], ["a@acme.com"])

    def test_duplicates(self):
        data = m.parse("email\nx@acme.com\nX@ACME.COM\nbadname\nx@test..com")
        self.assertEqual(data["counts"], {"duplicates": 1, "invalid": 2})

    def test_skip_and_missing(self):
        d = self.request(3)
        d["rows"][0]["company"] = ""
        d["rows"][1]["skip"] = True
        self.assertEqual(m.api("check", d)["n"], 1)

    def test_only_mailbox_test(self):
        d = self.request(4, "test")
        c, rows, _, _ = m.review(d)
        self.assertEqual([r["email"] for r in rows], [c["sender"]])

    def test_suppress(self):
        d = self.request(2)
        m.api("suppress", {"text": d["rows"][0]["email"]})
        self.assertEqual(
            m.review(d)[1], [{k: v for k, v in d["rows"][1].items() if k != "skip"}]
        )
        with self.assertRaises(m.Error):
            m.submit(d)

    def test_recheck(self):
        d = self.request()
        d["rows"][0]["company"] = "Changed"
        with self.assertRaises(m.Error):
            m.submit(d)

    def test_placeholder_and_header(self):
        for value in [
            "Hi {{business}}",
            "Hi\r\nCc: wrong",
            "Hi <%asm%>",
            "-gr_hcompany-",
        ]:
            with self.assertRaises(m.Error):
                m.sanitize_config(dict(self.cfg, subject=value), True)

    def test_send_approval(self):
        d = self.request()
        for field, val in [
            ("consent", False),
            ("confirm", "SEND 200"),
            ("key", "wrong"),
        ]:
            with self.assertRaises(m.Error):
                m.submit({**d, field: val})

    def test_demo_data_blocked_live(self):
        d = self.request()
        d.update(m.api("samples", {}))
        with self.assertRaises(m.Error):
            m.review(d)

    def test_app_password(self):
        self.assertEqual(
            m.delivery.secret_for(self.cfg["sender"], "abcd efgh ijkl mnop"),
            "abcdefghijklmnop",
        )
        self.assertEqual(
            m.delivery.secret_for("wrong@example.com", "abcdefghijklmnop"), ""
        )
        with self.assertRaises(m.Error):
            m.sanitize_config(dict(self.cfg, sender="x@outlook.com"), True)

    def test_101_blocked(self):
        with self.assertRaisesRegex(m.Error, "up to 100"):
            self.request(101)

    def test_test_email(self):
        d = self.request(5, "test")
        c, rows, _, _ = m.review(d)
        msg = m.payload(c, rows[0], "test")
        self.assertEqual(str(msg["To"]), self.cfg["sender"])
        self.assertTrue(str(msg["Subject"]).startswith("[Test]"))

    def test_footer_and_names(self):
        cfg = self.cfg
        row = {"email": "sample@example.com", "company": "Art & Co.", "first_name": ""}
        msg = m.payload(cfg, row, "live")
        self.assertIn("Art & Co.", str(msg["Subject"]))
        self.assertIn("Hi there,", msg.get_content())
        self.assertIn("reply with “Unsubscribe”", msg.get_content())
        self.assertIn("Demo address", msg.get_content())
        self.assertIn("mailto:", str(msg["List-Unsubscribe"]))
        self.assertEqual(msg["From"].addresses[0].addr_spec, cfg["sender"])
        self.assertEqual(msg["To"].addresses[0].addr_spec, row["email"])
        self.assertIsNone(msg["Cc"])
        self.assertIsNone(msg["Bcc"])
        self.assertEqual(msg.get_content_type(), "text/plain")
        with self.assertRaises(m.Error):
            m.sanitize_config(dict(cfg, address=""), True)
        personal = m.sanitize_config(dict(cfg, commercial=False, address=""), True)
        self.assertNotIn(
            "Advertisement", m.payload(personal, row, "live").get_content()
        )

    def test_gmail_tls_session(self):
        import ssl

        d = self.request()
        email = self.cfg["sender"]
        with patch("delivery.smtplib.SMTP_SSL") as server:
            client = server.return_value
            client.send_message.return_value = {}
            msg = m.payload(self.cfg, d["rows"][0], "live")
            session = m.delivery.Session(email, "abcd efgh ijkl mnop")
            status, note = session.deliver(msg)
            session.close()
            self.assertEqual(status, "Accepted")
            self.assertEqual(server.call_args.args, ("smtp.gmail.com", 465))
            context = server.call_args.kwargs["context"]
            self.assertTrue(context.check_hostname)
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            client.login.assert_called_once_with(email, "abcdefghijklmnop")
            client.send_message.assert_called_once_with(
                msg, from_addr=email, to_addrs=[d["rows"][0]["email"]]
            )
            client.quit.assert_called_once()

    def test_signin_no_message(self):
        with patch("delivery.smtplib.SMTP_SSL") as smtp:
            result = m.check_login(
                dict(sender=self.cfg["sender"], key="abcd efgh ijkl mnop")
            )
            self.assertTrue(result["verified"])
            smtp.return_value.send_message.assert_not_called()
            self.assertNotIn(b"abcdefghijklmnop", m.DB.read_bytes())

    @patch("delivery.Session.deliver", return_value=("Accepted", ""))
    def test_100_individual_messages(self, send):
        d = self.request(100)
        j = m.submit(d)["id"]
        self.assertEqual(self.wait()["counts"], {"Accepted": 100})
        self.assertEqual(send.call_count, 100)
        for i, call in enumerate(send.call_args_list):
            msg = call.args[0]
            self.assertEqual(len(msg["To"].addresses), 1)
            self.assertEqual(str(msg["To"]), d["rows"][i]["email"])
            self.assertIn(d["rows"][i]["company"], msg.get_content())
            self.assertNotIn("{{", msg.get_content())
        report = list(csv.reader(io.StringIO(m.download(j).decode("utf-8-sig"))))
        self.assertEqual(len(report), 101)
        self.assertNotIn(b"aaaabbbbccccdddd", m.DB.read_bytes())
        with self.assertRaises(m.Error):
            m.submit(d)

    @patch("delivery.Session.deliver", return_value=("Uncertain", "Check Sent"))
    def test_no_replay(self, send):
        d = self.request(2)
        job = m.submit(d)
        self.assertEqual(self.wait()["counts"], {"Uncertain": 1, "Pending": 1})
        send.return_value = ("Accepted", "")
        m.change(
            dict(
                job,
                action="resume",
                key=d["key"],
                sender=self.cfg["sender"],
                confirm="RESUME 1",
            )
        )
        self.assertEqual(self.wait()["counts"], {"Uncertain": 1, "Accepted": 1})
        self.assertEqual(send.call_count, 2)
        self.assertEqual(str(send.call_args.args[0]["To"]), d["rows"][1]["email"])

    def test_password_failure_stops(self):
        import smtplib

        with patch("delivery.smtplib.SMTP_SSL") as smtp:
            smtp.return_value.login.side_effect = smtplib.SMTPAuthenticationError(
                535, b"Test"
            )
            d = self.request(4)
            job = m.submit(d)
            self.assertEqual(self.wait()["counts"], {"Declined": 1, "Pending": 3})
            smtp.return_value.send_message.assert_not_called()
            m.change(dict(job, action="cancel"))
            self.assertEqual(self.wait()["counts"], {"Canceled": 4})

    def test_pause_and_exclude(self):
        entered = threading.Event()
        release = threading.Event()

        def respond(*args):
            entered.set()
            release.wait(2)
            return "Accepted", ""

        with patch("delivery.Session.deliver", side_effect=respond) as send:
            d = self.request(3)
            job = m.submit(d)
            self.assertTrue(entered.wait(3))
            m.change(dict(job, action="pause"))
            release.set()
            self.assertEqual(self.wait()["status"], "Paused")
            m.api("suppress", dict(text=d["rows"][-1]["email"]))
            m.change(
                dict(
                    job,
                    action="resume",
                    key=d["key"],
                    sender=self.cfg["sender"],
                    confirm="RESUME 2",
                )
            )
            self.assertEqual(self.wait()["counts"], {"Accepted": 2, "Excluded": 1})
            self.assertEqual(send.call_count, 2)

    def test_demo(self):
        d = self.request(100, "demo")
        d["key"] = ""
        m.submit(d)
        self.assertEqual(self.wait()["counts"], {"Simulated": 100})

    def test_draft(self):
        m.draft(dict(config={**self.cfg, "key": "aaaabbbbccccdddd"}))
        self.assertNotIn("key", m.api("initial", {})["config"])
        self.assertNotIn(b"aaaabbbbccccdddd", m.DB.read_bytes())


if __name__ == "__main__":
    unittest.main()
