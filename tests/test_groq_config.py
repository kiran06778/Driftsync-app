"""Tests for Groq API key configuration (.env persistence, Setup bridge API, and connection test)."""
import io
import json
import os
import sys
import tempfile
import types
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.modules.setdefault("webview", types.ModuleType("webview"))
import desktop_app as app  # noqa: E402
import timetable_ai  # noqa: E402


class _FakeResp:
    def __init__(self, body):
        self._body = body.encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class GroqConfigTests(unittest.TestCase):
    def test_parse_and_mask_key(self):
        self.assertEqual(app._parse_groq_key_input("  gsk_abc123456789  "), "gsk_abc123456789")
        self.assertEqual(app._parse_groq_key_input('GROQ_API_KEY="gsk_test12345"'), "gsk_test12345")
        self.assertEqual(app._parse_groq_key_input("export GROQ_API_KEY='gsk_test12345'"), "gsk_test12345")
        self.assertEqual(app._parse_groq_key_input("gsk_gsk_test12345"), "gsk_test12345")
        self.assertEqual(app._mask_api_key(""), "")
        self.assertEqual(app._mask_api_key("short"), "••••")
        self.assertEqual(app._mask_api_key("gsk_1234567890abcd"), "gsk_••••abcd")

    def test_save_env_var_preserves_other_settings_and_updates_environ(self):
        with tempfile.TemporaryDirectory() as d:
            env_path = Path(d) / ".env"
            env_path.write_text("# comment\nDEMO_MODE=1\nGROQ_API_KEY=\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("GROQ_API_KEY", None)
                app._save_env_var("GROQ_API_KEY", "gsk_live_key_9999", env_path=env_path)
                self.assertEqual(os.environ.get("GROQ_API_KEY"), "gsk_live_key_9999")
                text = env_path.read_text(encoding="utf-8")
                self.assertIn("# comment", text)
                self.assertIn("DEMO_MODE=1", text)
                self.assertIn("GROQ_API_KEY=gsk_live_key_9999", text)

                app._save_env_var("GROQ_API_KEY", "", env_path=env_path)
                self.assertIsNone(os.environ.get("GROQ_API_KEY"))
                self.assertIn("GROQ_API_KEY=\n", env_path.read_text(encoding="utf-8"))

    def test_api_set_and_get_groq_key_status(self):
        with tempfile.TemporaryDirectory() as d:
            env_path = Path(d) / ".env"
            with mock.patch.object(app, "BASE_DIR", Path(d)), \
                 mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("GROQ_API_KEY", None)
                api = app.Api()

                st0 = api.get_groq_key_status()
                self.assertFalse(st0["configured"])
                self.assertEqual(st0["masked"], "")

                bad = api.set_groq_key("gsk_bad\nline2")
                self.assertFalse(bad["success"])

                res = api.set_groq_key("gsk_example_12345678")
                self.assertTrue(res["success"])
                self.assertTrue(res["configured"])
                self.assertEqual(res["masked"], "gsk_••••5678")
                self.assertIsNone(res["warning"])
                self.assertIn("GROQ_API_KEY=gsk_example_12345678", env_path.read_text(encoding="utf-8"))

                st1 = api.get_groq_key_status()
                self.assertTrue(st1["configured"])
                self.assertEqual(st1["masked"], "gsk_••••5678")

                warn_res = api.set_groq_key("other_prefix_123456")
                self.assertTrue(warn_res["success"])
                self.assertIsNotNone(warn_res["warning"])

                cleared = api.set_groq_key("")
                self.assertTrue(cleared["success"])
                self.assertFalse(cleared["configured"])

    def test_groq_connection_outcomes(self):
        ok = app.test_groq_connection("gsk_12345", opener=lambda req: _FakeResp('{"data": []}'))
        self.assertTrue(ok["ok"])

        def raise_401(req):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))

        bad = app.test_groq_connection("gsk_bad", opener=raise_401)
        self.assertFalse(bad["ok"])
        self.assertIn("rejected", bad["message"])

        def raise_429(req):
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b""))

        limited = app.test_groq_connection("gsk_busy", opener=raise_429)
        self.assertTrue(limited["ok"])

        empty = app.test_groq_connection("")
        self.assertFalse(empty["ok"])

    def test_timetable_uses_updated_env_key(self):
        sample_plan = json.dumps({
            "days": [{"label": "Day 1", "slots": [{"time": "09:00 AM - 10:00 AM", "task": "Trees"}]}],
            "tips": ["Practice problems"],
        })
        seen_keys = []

        def fake_caller(sys_p, usr_p, key):
            seen_keys.append(key)
            return sample_plan

        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "gsk_dynamic_test_key"}, clear=False):
            res = timetable_ai.make_timetable("DSA", ["Trees"], 2, 4, "09:00 AM", caller=fake_caller)
            self.assertTrue(res["success"])
            self.assertEqual(res["source"], "Groq Reasoning Engine")
            self.assertEqual(seen_keys, ["gsk_dynamic_test_key"])

    def test_setup_page_has_groq_controls(self):
        html = (ROOT / "setup.html").read_text(encoding="utf-8")
        for token in ("groqKeyInput", "groqStatusTag", "saveGroqKey", "testGroqKey", "clearGroqKey", "loadGroqKeyStatus"):
            self.assertIn(token, html)


if __name__ == "__main__":
    unittest.main()
