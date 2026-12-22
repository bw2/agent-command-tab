"""A tab whose status in iTerm2 nothing sets for its agent (DashboardCore.update_session_tracking):
a Claude Code session started with a config folder that has no hooks of iTerm2's Claude Code
integration. Its row goes by what the app's own hooks report of its turn."""

import unittest
import unittest.mock

from agent_command_tab import dashboard_core
from agent_command_tab.dashboard_core import SECONDS_BEFORE_CLAUDE_CODES_OWN_IDLE_COUNTS_OVER_WORKING, DashboardCore
from gathered_window_builders import make_agent_session, make_gathered_tab, make_gathered_window
from hook_event_builders import make_event


class TabWhoseStatusInIterm2NothingSetsTestCase(unittest.TestCase):
    """A core with one iTerm2 tab (session s1) running Claude Code as process 101, whose status in
    iTerm2 is STATUS_SET_IN_ITERM2 and stays so."""

    STATUS_SET_IN_ITERM2 = None

    def setUp(self):
        self.core = DashboardCore(lambda snapshot: None, lambda message: None)
        self.core.agent_sessions = {"s1": make_agent_session(101)}
        self.core.gathered_windows = [make_gathered_window("w1", [make_gathered_tab(
            "t1", "s1", "claude", 101, status_set_in_iterm2=self.STATUS_SET_IN_ITERM2, status=self.STATUS_SET_IN_ITERM2)])]
        self.first_session = self.core.gathered_windows[0]["tabs"][0]["first_session"]
        self.claude_code_status = None  # Claude Code's own report of its session (report_claude_codes_own_status)
        for name, replacement in (("list_descendant_processes", lambda process_id: []),
                                  ("read_claude_code_session_status", lambda config_folder, process_id: self.claude_code_status)):
            patch = unittest.mock.patch.object(dashboard_core, name, replacement)
            patch.start()
            self.addCleanup(patch.stop)

    def report_claude_codes_own_status(self, status):
        """Has Claude Code's own report of the session (its session file) say status from now on."""
        self.core.claude_agents_by_process_id = {101: {"config_folder": None}}
        self.claude_code_status = status

    def track(self, now, status_set_in_iterm2=None):
        self.first_session["status_set_in_iterm2"] = status_set_in_iterm2 or self.first_session["status_set_in_iterm2"]
        self.core.update_session_tracking(now)
        return self.first_session["status"]


class StatusTheAgentsOwnHooksReportTests(TabWhoseStatusInIterm2NothingSetsTestCase):
    STATUS_SET_IN_ITERM2 = "idle"  # as the tab's last agent left it

    def setUp(self):
        super().setUp()
        self.assertEqual(self.track(1.0), "idle")  # the app first sees the tab

    def test_a_prompt_starts_a_turn_and_its_stop_ends_it_though_iterm2s_value_never_changes(self):
        self.core.note_hook_event(make_event("UserPromptSubmit", 101, sent_at=5.0))
        self.assertEqual(self.track(6.0), "working")
        self.assertEqual(self.core.session_tracking_by_session_id["s1"]["turn_started_at"], 6.0)
        self.core.note_hook_event(make_event("PostToolUse", 101, sent_at=7.0))  # a command of the turn
        self.assertEqual(self.track(8.0), "working")
        self.core.note_hook_event(make_event("Stop", 101, sent_at=9.0))
        self.assertEqual(self.track(10.0), "idle")
        self.assertEqual(self.core.session_tracking_by_session_id["s1"]["last_turn_ended_at"], 10.0)  # so it shows done until seen

    def test_a_question_or_a_permission_prompt_makes_the_row_ask_until_it_is_answered(self):
        self.core.note_hook_event(make_event("UserPromptSubmit", 101, sent_at=5.0))
        self.track(6.0)
        self.core.screen_check_needed.clear()
        self.core.note_hook_event(make_event("PermissionRequest", 101, sent_at=7.0))
        self.assertEqual(self.track(8.0), "waiting")
        self.assertTrue(self.core.screen_check_needed.is_set())  # whether it was answered is checked from now on
        self.assertNotIn("last_turn_ended_at", self.core.session_tracking_by_session_id["s1"])
        self.core.note_hook_event(make_event("PostToolUse", 101, sent_at=20.0))  # answered: the question's, or the approved command's
        self.assertEqual(self.track(21.0), "working")
        self.assertEqual(self.core.session_tracking_by_session_id["s1"]["turn_started_at"], 6.0)  # the same turn
        self.core.note_hook_event(make_event("Stop", 101, sent_at=25.0))
        self.assertEqual(self.track(26.0), "idle")

    def test_a_dialog_answered_no_or_esc_which_no_event_tells_stays_until_the_next_prompt(self):
        self.core.note_hook_event(make_event("PermissionRequest", 101, sent_at=7.0))
        self.assertEqual(self.track(8.0), "waiting")
        self.assertEqual(self.track(500.0), "waiting")  # what is read of the dialog tells whether it was answered
        self.core.note_hook_event(make_event("UserPromptSubmit", 101, sent_at=600.0))
        self.assertEqual(self.track(601.0), "working")

    def test_what_the_hooks_reported_before_the_app_first_saw_the_tab_doesnt_replace_iterm2s_value(self):
        # A turn interrupted with Esc before the app started sent no Stop: its prompt is the hooks' last word.
        self.core.note_hook_event(make_event("UserPromptSubmit", 101, sent_at=0.5))
        self.assertEqual(self.track(2.0), "idle")

    def test_a_dialog_opened_before_the_app_first_saw_the_tab_counts_while_claude_codes_own_report_says_it_waits(self):
        # The app restarted while a question waited for its answer: the saved hook state has its dialog.
        self.core.note_hook_event(make_event("PermissionRequest", 101, sent_at=0.5))
        self.report_claude_codes_own_status("waiting")
        self.assertEqual(self.track(2.0), "waiting")
        self.report_claude_codes_own_status("idle")  # answered No or Esc, which no event tells
        self.assertEqual(self.track(3.0), "idle")

    def test_a_value_iterm2_sets_after_the_hooks_report_counts(self):
        self.core.note_hook_event(make_event("PermissionRequest", 101, sent_at=5.0))
        self.assertEqual(self.track(6.0), "waiting")
        self.assertEqual(self.track(7.0, "working"), "working")  # iTerm2's value is set for this agent after all
        self.core.note_hook_event(make_event("PermissionRequest", 101, sent_at=8.0))
        self.assertEqual(self.track(9.0), "waiting")  # and what the hooks report after that counts again

    def test_claude_codes_own_idle_ends_a_turn_interrupted_with_esc_which_sends_no_stop(self):
        self.report_claude_codes_own_status("busy")
        self.core.note_hook_event(make_event("UserPromptSubmit", 101, sent_at=5.0))
        self.assertEqual(self.track(6.0), "working")
        self.report_claude_codes_own_status("idle")
        self.assertEqual(self.track(7.0), "working")  # its own report may lag a turn's start
        self.assertEqual(self.track(5.0 + SECONDS_BEFORE_CLAUDE_CODES_OWN_IDLE_COUNTS_OVER_WORKING), "idle")
        self.assertNotIn("last_turn_ended_at", self.core.session_tracking_by_session_id["s1"])  # no turn end was reported

    def test_a_tab_in_a_terminal_that_reports_no_agent_status_goes_by_its_agents_own_report_as_before(self):
        self.core.gathered_windows[0]["terminal_name"] = "tmux"
        self.first_session["status_set_in_iterm2"] = None
        self.report_claude_codes_own_status("idle")
        self.core.note_hook_event(make_event("UserPromptSubmit", 101, sent_at=5.0))
        self.assertEqual(self.track(6.0), "idle")


class TabWithNoStatusInIterm2Tests(TabWhoseStatusInIterm2NothingSetsTestCase):
    """iTerm2 has no status at all for the tab, and Claude Code's own report of the session can't
    be read (its session file is gone)."""

    def test_the_turns_the_hooks_report_start_and_end_and_the_row_waits_at_its_prompt_between_them(self):
        self.assertIsNone(self.track(1.0))  # nothing reported yet: "unknown" in the list
        self.core.note_hook_event(make_event("UserPromptSubmit", 101, sent_at=5.0))
        self.assertEqual(self.track(6.0), "working")
        self.core.note_hook_event(make_event("Stop", 101, sent_at=9.0))
        self.assertEqual(self.track(10.0), "idle")
        self.assertEqual(self.core.session_tracking_by_session_id["s1"]["last_turn_ended_at"], 10.0)  # so it shows done until seen

    def test_a_turn_end_from_before_the_app_first_saw_the_tab_leaves_it_at_its_prompt(self):
        self.core.note_hook_event(make_event("UserPromptSubmit", 101, sent_at=0.2))
        self.core.note_hook_event(make_event("Stop", 101, sent_at=0.5))
        self.assertEqual(self.track(1.0), "idle")
        self.assertNotIn("last_turn_ended_at", self.core.session_tracking_by_session_id["s1"])  # a turn long over isn't "done"

    def test_a_turn_that_failed_is_failed_not_idle(self):
        self.core.note_hook_event(make_event("UserPromptSubmit", 101, sent_at=5.0))
        self.core.note_hook_event(make_event("StopFailure", 101, sent_at=9.0, error="server_error"))
        self.assertEqual(self.track(10.0), "failed")

    def test_with_claude_codes_own_report_the_list_goes_by_that_between_turns_as_before(self):
        self.report_claude_codes_own_status("busy")  # a turn the hooks didn't report: after a background task's notice, say
        self.core.note_hook_event(make_event("UserPromptSubmit", 101, sent_at=0.2))
        self.core.note_hook_event(make_event("Stop", 101, sent_at=0.5))
        self.assertIsNone(self.track(1.0))


if __name__ == "__main__":
    unittest.main()
