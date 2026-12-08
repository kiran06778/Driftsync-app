"""Session Lock opt-in feature tests: toggle wiring, quit refusal, pause/stop lock,
power-off handling, and LaunchAgent watchdog installation/removal."""
import json
import plistlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.modules.setdefault("webview", types.ModuleType("webview"))
import desktop_app as app  # noqa: E402
import platform_bridge  # noqa: E402


class FakeClock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


class SessionLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        app.DB_PATH = Path(self.tmp.name) / "test.db"
        app.init_db()
        self.clock = FakeClock()
        patches = [
            mock.patch.object(app, "STRICT_PATH", Path(self.tmp.name) / "strict_block.json"),
            mock.patch.object(app, "PREFS_PATH", Path(self.tmp.name) / "prefs.json"),
            mock.patch.object(app.time, "time", self.clock),
            mock.patch.object(app, "friction_window", mock.MagicMock()),
            mock.patch.object(app, "grace_window", mock.MagicMock()),
            mock.patch.object(app, "check_macos_permissions", return_value=True),
            mock.patch.object(app.platform_bridge, "notify", return_value=True),
            mock.patch.object(app.platform_bridge, "chime", return_value=True),
            mock.patch.object(app.platform_bridge, "bring_app_to_front"),
            mock.patch.object(app.platform_bridge, "hide_app"),
            mock.patch.object(app.platform_bridge, "stop_alarm"),
            mock.patch.object(app.platform_bridge, "inform", return_value=True),
            mock.patch.object(app.platform_bridge, "confirm", return_value=True),
            mock.patch.object(app.platform_bridge, "install_session_lock_watchdog", return_value=True),
            mock.patch.object(app.platform_bridge, "remove_session_lock_watchdog", return_value=True),
            mock.patch.object(app, "show_alarm_overlay"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.reset_globals()
        self.api = app.Api()
        self.addCleanup(self.reset_globals)

    def reset_globals(self):
        app.strict_block.clear()
        app.strict_block["active"] = False
        app.timer_is_running = False
        app.app_quitting = False
        app.system_powering_off = False
        app.live_session = None
        app.current_user = {"id": 1, "username": "student"}
        app.active_session_config.update({
            "goal": "Study algorithms",
            "mode": "College",
            "strictness": "2",
            "duration": 25,
            "shortBreak": 5,
            "longBreak": 15,
            "blocklist": ["Instagram"],
            "allowlist": [],
            "smartYouTube": True,
            "deskCheck": False,
            "sessionLock": False,
            "sessionType": "FOCUS",
        })

    def test_session_lock_defaults_off_and_coerces_bool(self):
        self.assertFalse(app.active_session_config["sessionLock"])
        self.assertFalse(app.session_lock_enabled())
        self.api.save_session_config({"strictness": "2", "sessionLock": 1})
        self.assertIs(app.active_session_config["sessionLock"], True)
        self.assertTrue(app.session_lock_enabled())

    def test_level2_with_session_lock_allows_pause_but_blocks_quit_and_early_stop(self):
        self.api.save_session_config({"strictness": "2", "duration": 25, "sessionLock": True})
        self.assertTrue(self.api.set_timer_state(True, "FOCUS"))
        self.assertTrue(app.strict_locked())
        app.platform_bridge.install_session_lock_watchdog.assert_called_once()

        # Cmd+Q / closing window is refused
        self.assertFalse(app._confirm_quit())
        title, msg = app.platform_bridge.inform.call_args[0]
        self.assertIn("Session Lock", title)
        self.assertIn("25 min", msg)

        # Level 2 pauses are still allowed (clock pauses and resumes)
        self.clock.now += 60
        self.assertTrue(self.api.set_timer_state(False, "FOCUS", True))
        self.assertIsNone(app.strict_block["ends_at"])
        self.clock.now += 120
        self.assertTrue(self.api.set_timer_state(True, "FOCUS", True))
        self.assertIsNotNone(app.strict_block["ends_at"])

        # Early stop and break are still refused
        self.assertFalse(self.api.set_timer_state(False, "FOCUS"))
        self.assertFalse(self.api.set_timer_state(True, "SHORT_BREAK"))

        # When timer finishes, lock lifts, watchdog is removed, and quit is allowed
        self.clock.now += 25 * 60
        self.assertFalse(app.strict_locked())
        app.platform_bridge.remove_session_lock_watchdog.assert_called()
        self.assertTrue(app._confirm_quit())

    def test_power_off_unloads_watchdog_and_allows_quit(self):
        self.api.save_session_config({"strictness": "2", "duration": 25, "sessionLock": True})
        self.api.set_timer_state(True, "FOCUS")
        self.assertFalse(app._confirm_quit())

        app._on_system_power_off()
        app.platform_bridge.remove_session_lock_watchdog.assert_called()
        self.assertTrue(app._confirm_quit())

    def test_restore_after_force_quit_preserves_session_lock_and_level(self):
        self.api.save_session_config({"strictness": "2", "duration": 25, "sessionLock": True})
        self.api.set_timer_state(True, "FOCUS")
        app.platform_bridge.install_session_lock_watchdog.reset_mock()

        # Simulate process restart 5 minutes later
        app.strict_block.clear()
        app.strict_block["active"] = False
        app.timer_is_running = False
        self.clock.now += 300

        self.assertEqual(app.restore_strict_block(), "resumed")
        self.assertTrue(app.active_session_config["sessionLock"])
        self.assertEqual(app.current_level(), "2")
        app.platform_bridge.install_session_lock_watchdog.assert_called_once()

    def test_ui_wiring_present(self):
        setup_html = (ROOT / "setup.html").read_text(encoding="utf-8")
        index_html = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="sessionLockToggle"', setup_html)
        self.assertIn("sessionLock:", setup_html)
        self.assertIn("config.sessionLock", index_html)


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_launch_agent_plist_install_and_remove(self):
        agents_dir = Path(self.tmp.name) / "LaunchAgents"
        strict_path = Path(self.tmp.name) / "strict_block.json"
        strict_path.write_text('{"active": true}', encoding="utf-8")

        with mock.patch.object(platform_bridge, "IS_MAC", True), \
             mock.patch.object(platform_bridge.subprocess, "run", return_value=mock.Mock(returncode=0)) as run_mock:
            ok = platform_bridge.install_session_lock_watchdog(
                strict_path, ROOT, pid=12345, launch_agents_dir=agents_dir
            )
            self.assertTrue(ok)
            plist_path = agents_dir / f"{platform_bridge.SESSION_LOCK_LABEL}.plist"
            self.assertTrue(plist_path.exists())
            plist = plistlib.loads(plist_path.read_bytes())
            self.assertEqual(plist["Label"], platform_bridge.SESSION_LOCK_LABEL)
            self.assertEqual(plist["KeepAlive"], {"PathState": {str(strict_path): True}})
            self.assertIn("--watchdog", plist["ProgramArguments"])
            self.assertTrue(any("bootstrap" in c.args[0] for c in run_mock.call_args_list))

            platform_bridge.remove_session_lock_watchdog(launch_agents_dir=agents_dir)
            self.assertFalse(plist_path.exists())
            self.assertTrue(any("bootout" in c.args[0] for c in run_mock.call_args_list))

    def test_watchdog_should_keep_alive(self):
        strict_path = Path(self.tmp.name) / "strict_block.json"
        self.assertEqual(platform_bridge._watchdog_should_keep_alive(strict_path, now=1000), (False, None))

        strict_path.write_text(json.dumps({"active": True, "ends_at": 1100, "pid": 42}), encoding="utf-8")
        self.assertEqual(platform_bridge._watchdog_should_keep_alive(strict_path, now=1000), (True, 42))
        self.assertEqual(platform_bridge._watchdog_should_keep_alive(strict_path, now=1096), (False, None))

        strict_path.write_text(json.dumps({"active": True, "ends_at": None, "pid": 99}), encoding="utf-8")
        self.assertEqual(platform_bridge._watchdog_should_keep_alive(strict_path, now=1000), (True, 99))


class CustomDurationAndPauseTests(unittest.TestCase):
    def test_backend_allows_300_min_and_caps_at_480(self):
        api = app.Api()
        api.save_session_config({"strictness": "2", "duration": 300})
        self.assertEqual(app.active_session_config["duration"], 300)

        api.save_session_config({"strictness": "2", "duration": 600})
        self.assertEqual(app.active_session_config["duration"], 480)

    def test_setup_and_index_custom_duration_and_pause_scaling(self):
        setup_html = (ROOT / "setup.html").read_text(encoding="utf-8")
        index_html = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="customDurBtn"', setup_html)
        self.assertIn('id="customDurInput"', setup_html)
        self.assertNotIn("customPause", setup_html)
        self.assertIn("function pauseLimitFor(level, mins)", index_html)
        self.assertIn("Math.floor((parseFloat(mins) || 30) / 30)", index_html)
        self.assertIn("PAUSE_COOLDOWN_SEC = 1800", index_html)


if __name__ == "__main__":
    unittest.main()
