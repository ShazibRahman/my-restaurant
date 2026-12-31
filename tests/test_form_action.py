import logging
import unittest
from types import SimpleNamespace

from pydantic import BaseModel

from app.backend.exceptions import DomainValidationError
from app.web.form_action import execute_action, run_action


class Payload(BaseModel):
    qty: int


class FormActionTests(unittest.TestCase):
    def setUp(self):
        self.request = SimpleNamespace(
            client=SimpleNamespace(host="1.2.3.4"),
            method="POST",
            url=SimpleNamespace(path="/things"),
            app=SimpleNamespace(state=SimpleNamespace(admin_path="/admin")),
        )
        self.log = logging.getLogger("restaurant.test_actions")

    def test_run_action_returns_result_and_logs_success(self):
        with self.assertLogs(self.log, level="INFO") as logs:
            ok, result = run_action(
                self.request,
                event="thing_saved",
                parse=lambda: Payload(qty="2"),
                action=lambda data: data.qty * 2,
                actor="owner@example.com",
                log=self.log,
            )
        self.assertTrue(ok)
        self.assertEqual(result, 4)
        self.assertIn("1.2.3.4 - thing_saved admin='owner@example.com'", "\n".join(logs.output))

    def test_parse_rejection_logs_derived_name_and_stage(self):
        with self.assertLogs(self.log, level="WARNING") as logs:
            ok, outcome = run_action(
                self.request,
                event="thing_saved",
                parse=lambda: Payload(qty="bad"),
                action=lambda data: data.qty,
                log=self.log,
            )
        self.assertFalse(ok)
        exc, stage, message = outcome
        self.assertIsInstance(exc, Exception)
        self.assertEqual(stage, "form")
        self.assertIn("valid integer", message)
        self.assertIn("1.2.3.4 - thing_saved_rejected stage=form", "\n".join(logs.output))

    def test_custom_event_names_and_parse_stage_are_used(self):
        with self.assertLogs(self.log, level="WARNING") as logs:
            ok, outcome = run_action(
                self.request,
                event="thing_saved",
                parse=lambda: Payload(qty="bad"),
                action=lambda data: data.qty,
                rejected_event="thing_create_rejected",
                parse_stage="validation",
                log=self.log,
            )
        self.assertFalse(ok)
        self.assertEqual(outcome[1], "validation")
        self.assertIn("thing_create_rejected stage=validation", "\n".join(logs.output))

        def failing(_data):
            raise DomainValidationError("nope")

        with self.assertLogs(self.log, level="WARNING") as logs:
            ok, outcome = run_action(
                self.request,
                event="thing_saved",
                parse=lambda: Payload(qty="1"),
                action=failing,
                action_error_event="thing_failed",
                log=self.log,
            )
        self.assertFalse(ok)
        self.assertEqual((outcome[1], outcome[2]), ("action", "nope"))
        self.assertIn("thing_failed stage=action", "\n".join(logs.output))

    def test_success_logs_method_path_and_static_or_callable_detail(self):
        created = []

        def action(data):
            created.append(42)
            return data.qty

        with self.assertLogs(self.log, level="INFO") as logs:
            ok, _ = run_action(
                self.request, event="thing_saved", parse=lambda: Payload(qty="2"),
                action=action,
                actor="owner@example.com", log=self.log,
                detail=lambda: f"thing_id={created[-1]} qty=2",
            )
        self.assertTrue(ok)
        line = "\n".join(logs.output)
        self.assertIn("thing_saved admin='owner@example.com'", line)
        self.assertIn("method=POST path='/things'", line)
        self.assertIn("thing_id=42 qty=2", line)

        with self.assertLogs(self.log, level="INFO") as logs:
            ok, result = run_action(
                self.request, event="thing_saved", parse=lambda: Payload(qty="2"),
                action=lambda data: data.qty * 2,
                log=self.log, detail="thing_id=7",
            )
        self.assertTrue(ok)
        self.assertEqual(result, 4)
        self.assertIn("method=POST path='/things' thing_id=7", "\n".join(logs.output))

    def test_success_detail_failure_does_not_break_mutation(self):
        def broken_detail():
            raise RuntimeError("detail exploded")

        with self.assertLogs(self.log, level="INFO") as logs:
            ok, result = run_action(
                self.request, event="thing_saved", parse=lambda: Payload(qty="2"),
                action=lambda data: data.qty * 2, log=self.log,
                detail=broken_detail,
            )
        self.assertTrue(ok)
        self.assertEqual(result, 4)
        line = "\n".join(logs.output)
        self.assertIn("thing_saved", line)
        self.assertIn("method=POST path='/things'", line)
        self.assertNotIn("detail exploded", line)

    def test_rejected_logs_method_path_detail_and_detail_failure_is_guarded(self):
        def broken_detail():
            raise RuntimeError("detail exploded")

        with self.assertLogs(self.log, level="WARNING") as logs:
            ok, _ = run_action(
                self.request, event="thing_saved", parse=lambda: Payload(qty="bad"),
                action=lambda data: data.qty, log=self.log, detail="subject_id=9",
            )
        self.assertFalse(ok)
        line = "\n".join(logs.output)
        self.assertIn("thing_saved_rejected stage=form", line)
        self.assertIn("method=POST path='/things' subject_id=9", line)

        with self.assertLogs(self.log, level="WARNING") as logs:
            ok, outcome = run_action(
                self.request, event="thing_saved", parse=lambda: Payload(qty="bad"),
                action=lambda data: data.qty, log=self.log, detail=broken_detail,
            )
        self.assertFalse(ok)
        self.assertEqual(outcome[1], "form")
        self.assertIn("thing_saved_rejected stage=form", "\n".join(logs.output))
        self.assertNotIn("detail exploded", "\n".join(logs.output))

    def test_failure_exceptions_use_failure_event(self):
        def failing(_data):
            raise RuntimeError("storage down") from OSError("disk full")

        with self.assertLogs(self.log, level="ERROR") as logs:
            ok, outcome = run_action(
                self.request,
                event="item_saved",
                parse=lambda: Payload(qty="1"),
                action=failing,
                failure_exceptions=(RuntimeError,),
                failure_event="item_failed",
                log=self.log,
                detail="item_id=3",
            )
        self.assertFalse(ok)
        exc, stage, message = outcome
        self.assertIsInstance(exc, RuntimeError)
        self.assertEqual((stage, message), ("action", "storage down"))
        output = "\n".join(logs.output)
        self.assertIn("item_failed stage=action", output)
        self.assertIn("method=POST path='/things' item_id=3", output)
        self.assertIn("Traceback", output)
        self.assertIn("disk full", output)

    def test_admin_path_is_sanitized_in_logged_path(self):
        request = SimpleNamespace(
            client=SimpleNamespace(host="1.2.3.4"),
            method="POST",
            url=SimpleNamespace(path="/secret-staff/orders/1/status"),
            app=SimpleNamespace(state=SimpleNamespace(admin_path="/secret-staff")),
        )
        with self.assertLogs(self.log, level="INFO") as logs:
            ok, _ = run_action(request, event="thing_saved", action=lambda _: None, log=self.log)
        self.assertTrue(ok)
        output = "\n".join(logs.output)
        self.assertIn("path='<admin>/orders/1/status'", output)
        self.assertNotIn("/secret-staff", output)

        bare = SimpleNamespace(
            client=SimpleNamespace(host="1.2.3.4"),
            method="POST",
            url=SimpleNamespace(path="/things"),
        )
        with self.assertLogs(self.log, level="INFO") as logs:
            ok, _ = run_action(bare, event="thing_saved", action=lambda _: None, log=self.log)
        self.assertTrue(ok)
        self.assertIn("path='/things'", "\n".join(logs.output))

    def test_execute_action_redirects_success_and_errors(self):
        ok = execute_action(
            self.request,
            event="thing_saved",
            parse=lambda: Payload(qty="1"),
            action=lambda data: data.qty,
            ok_path="/done?x=1",
            ok_message="Saved.",
            error_path="/form",
            log=self.log,
        )
        self.assertEqual(ok.status_code, 303)
        self.assertIn("ok=Saved.", ok.headers["location"])

        bad = execute_action(
            self.request,
            event="thing_saved",
            parse=lambda: Payload(qty="bad"),
            action=lambda data: data.qty,
            ok_path="/done",
            error_path="/form",
            log=self.log,
        )
        self.assertEqual(bad.status_code, 303)
        self.assertTrue(bad.headers["location"].startswith("/form?err="))


if __name__ == "__main__":
    unittest.main()
