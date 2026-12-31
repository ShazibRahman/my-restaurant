import unittest
from email.header import decode_header, make_header
from unittest import mock

from app.backend.emailing import InlineImage, SmtpEmailSender, build_email_sender_from_env


class SmtpEmailSenderTests(unittest.TestCase):
    def test_starttls_send_builds_message_and_logs_in(self):
        sender = SmtpEmailSender(
            host="smtp.example.com", port=587, username="user", password="secret",
            from_email="no-reply@example.com", from_name="My Restaurant", starttls=True,
            category_header="X-MT-Category", category="Password Reset",
        )
        with mock.patch("app.backend.emailing.smtp_email_sender.smtplib.SMTP") as smtp_cls:
            client = smtp_cls.return_value.__enter__.return_value
            sender.send(
                "owner@example.com", "Reset password", "body text", html="<b>html body</b>",
                inline_images=[InlineImage("brand-logo", b"png-bytes", "logo.png")],
            )
        smtp_cls.assert_called_once()
        args, kwargs = smtp_cls.call_args
        self.assertEqual(args[:2], ("smtp.example.com", 587))
        self.assertEqual(kwargs["timeout"], 20)
        self.assertEqual(client.ehlo.call_count, 2)
        client.starttls.assert_called_once()
        client.login.assert_called_once_with("user", "secret")
        client.send_message.assert_called_once()
        message = client.send_message.call_args.args[0]
        self.assertEqual(message["To"], "owner@example.com")
        self.assertEqual(message["Subject"], "Reset password")
        self.assertIn("no-reply@example.com", message["From"])
        self.assertIn("My Restaurant", message["From"])
        self.assertEqual(message["X-MT-Category"], "Password Reset")
        self.assertIn("body text", message.get_body(preferencelist=("plain",)).get_content())
        self.assertIn("html body", message.get_body(preferencelist=("html",)).get_content())
        related = [part for part in message.walk() if part.get_content_type() == "image/png"]
        self.assertEqual(len(related), 1)
        self.assertEqual(related[0]["Content-ID"], "<brand-logo>")
        self.assertIn("My Restaurant", str(make_header(decode_header(str(message["From"])))))

        ascii_sender = SmtpEmailSender(
            host="smtp.example.com", port=587, username="user", password="secret",
            from_email="no-reply@example.com", from_name="Café — My Restaurant", starttls=False,
        )
        with mock.patch("app.backend.emailing.smtp_email_sender.smtplib.SMTP") as smtp_cls:
            client = smtp_cls.return_value.__enter__.return_value
            ascii_sender.send("owner@example.com", "Subject", "Text")
        decoded_from = str(make_header(decode_header(str(client.send_message.call_args.args[0]["From"]))))
        self.assertIn("Café — My Restaurant", decoded_from)

    def test_ssl_uses_smtp_ssl_and_ignores_starttls(self):
        sender = SmtpEmailSender(
            host="smtp.example.com", port=465, username="user", password="secret",
            from_email="no-reply@example.com", starttls=True, use_ssl=True,
        )
        with mock.patch("app.backend.emailing.smtp_email_sender.smtplib.SMTP") as smtp_cls, \
             mock.patch("app.backend.emailing.smtp_email_sender.smtplib.SMTP_SSL") as ssl_cls:
            client = ssl_cls.return_value.__enter__.return_value
            sender.send("owner@example.com", "Subject", "Text")
        smtp_cls.assert_not_called()
        ssl_cls.assert_called_once()
        client.starttls.assert_not_called()
        client.login.assert_called_once_with("user", "secret")
        client.send_message.assert_called_once()

    def test_factory_disabled_and_invalid_config(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(build_email_sender_from_env())
        with mock.patch.dict("os.environ", {"EMAIL_BACKEND": "disabled"}, clear=True):
            self.assertIsNone(build_email_sender_from_env())
        with mock.patch.dict("os.environ", {"EMAIL_BACKEND": "smtp", "SMTP_HOST": "smtp.example.com"}, clear=True):
            self.assertIsNone(build_email_sender_from_env())
        env = {
            "EMAIL_BACKEND": "smtp",
            "SMTP_HOST": "smtp.example.com",
            "SMTP_PORT": "not-a-port",
            "SMTP_USERNAME": "user",
            "SMTP_PASSWORD": "secret",
            "SMTP_FROM_EMAIL": "no-reply@example.com",
        }
        with mock.patch.dict("os.environ", env, clear=True):
            self.assertIsNone(build_email_sender_from_env())
        env["SMTP_PORT"] = "587"
        env["SMTP_USE_SSL"] = "true"
        env["SMTP_TIMEOUT_SECONDS"] = "45"
        env["EMAIL_CATEGORY_HEADER"] = "X-MT-Category"
        env["EMAIL_CATEGORY"] = "Password Reset"
        with mock.patch.dict("os.environ", env, clear=True):
            sender = build_email_sender_from_env()
            self.assertIsInstance(sender, SmtpEmailSender)
            self.assertTrue(sender.use_ssl)
            self.assertEqual(sender.from_email, "no-reply@example.com")
            self.assertEqual(sender.from_name, "My Restaurant")
            self.assertEqual(sender.category_header, "X-MT-Category")
            self.assertEqual(sender.category, "Password Reset")
            self.assertEqual(sender.timeout, 45)
