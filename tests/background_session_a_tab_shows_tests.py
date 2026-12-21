"""A Claude Code tab that sent its conversation to the background (/background, or ← on an empty
prompt): its own process only shows the background session, which Claude Code's daemon runs
outside every tab, and the row goes by that session
(DashboardCore.follow_the_background_sessions_that_tabs_show)."""

import json
import os
import tempfile
import unittest
import unittest.mock

from agent_command_tab import dashboard_core
from agent_command_tab.agent_process_tree import ProcessInfo
from agent_command_tab.dashboard_core import DashboardCore
from gathered_window_builders import make_gathered_tab, make_gathered_window
from hook_event_builders import make_event

JOB_ID = "e2c87e49"
TAB_PROCESS_ID = 101  # the tab's own Claude Code, which shows the background session
BACKGROUND_PROCESS_ID = 202  # the background session's, which the daemon runs
BACKGROUND_PROCESS_STARTED_AT = 50.0


class BackgroundSessionATabShowsTests(unittest.TestCase):
    """A core with one iTerm2 tab, s1, running Claude Code as process 101, for which iTerm2 has no
    status (the config folder has no hooks of iTerm2's Claude Code integration), and a background
    session in /bg as process 202, as `claude agents --json` lists it. Their session files are in
    a config folder of their own, as Claude Code 2.1.348 writes them."""

    def setUp(self):
        self.snapshots = []
        self.core = DashboardCore(self.snapshots.append, lambda message: None)
        self.core.gathered_windows = [make_gathered_window("w1", [make_gathered_tab("t1", "s1", "claude --verbose", TAB_PROCESS_ID)])]
        temporary_folder = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_folder.cleanup)
        self.config_folder = temporary_folder.name
        os.mkdir(os.path.join(self.config_folder, "sessions"))
        self.write_session_file(TAB_PROCESS_ID, {"kind": "interactive", "status": "idle", "parkedJobId": JOB_ID})
        self.write_session_file(BACKGROUND_PROCESS_ID, {"kind": "bg", "jobId": JOB_ID, "status": "busy"})
        self.core.claude_agents_by_process_id = {BACKGROUND_PROCESS_ID: {
            "pid": BACKGROUND_PROCESS_ID, "id": JOB_ID, "kind": "background", "cwd": "/bg", "sessionId": "9b8e092e",
            "name": "commit-json-hpp-fix", "status": "busy", "state": "working", "config_folder": self.config_folder}}
        self.running_process_ids = {TAB_PROCESS_ID, BACKGROUND_PROCESS_ID}
        for name, replacement in (
                ("process_is_alive", lambda process_id: process_id in self.running_process_ids),
                ("process_is_stopped", lambda process_id: False),
                ("list_descendant_processes", lambda process_id, maximum_depth=None: []),
                ("read_process_current_folder", lambda process_id: "/bg" if process_id == BACKGROUND_PROCESS_ID else "/p"),
                ("read_process_info", lambda process_id: ProcessInfo(process_id, 1, "2.1.348", BACKGROUND_PROCESS_STARTED_AT)
                 if process_id in self.running_process_ids else None)):
            patch = unittest.mock.patch.object(dashboard_core, name, replacement)
            patch.start()
            self.addCleanup(patch.stop)

    def write_session_file(self, process_id, fields):
        with open(os.path.join(self.config_folder, "sessions", f"{process_id}.json"), "w") as session_file:
            json.dump(dict(fields, pid=process_id), session_file)

    def publish(self):
        """Publishes a snapshot; returns the tab's row."""
        self.core.publish_snapshot_if_changed()
        return self.snapshots[-1].monitors[0].windows[0].agent_sessions[0]

    def test_the_tabs_agent_is_the_background_session_its_session_file_names(self):
        self.publish()
        agent_session = self.core.agent_sessions["s1"]
        self.assertEqual((agent_session["process_id"], agent_session["process_id_that_shows_it"]),
                         (BACKGROUND_PROCESS_ID, TAB_PROCESS_ID))
        self.assertEqual((agent_session["started_at"], agent_session["working_folder"]), (BACKGROUND_PROCESS_STARTED_AT, "/bg"))

    def test_a_question_of_the_background_session_makes_the_row_ask_and_the_row_cant_be_paused(self):
        self.write_session_file(BACKGROUND_PROCESS_ID, {"kind": "bg", "jobId": JOB_ID, "status": "waiting", "waitingFor": "input needed"})
        row = self.publish()
        self.assertEqual((row.status, row.agent_session_name, row.tab_title), ("asking", "commit-json-hpp-fix", "commit-json-hpp-fix"))
        self.assertFalse(row.can_be_paused_while_it_runs)

    def test_the_row_goes_by_the_background_sessions_own_report_rather_than_the_tabs_value_in_iterm2(self):
        # The value the tab's own process left in iTerm2, which nothing changes while it only shows
        # the background session; nor does a question asked before the app started count by its hook event.
        self.core.gathered_windows[0]["tabs"][0]["first_session"].update(status_set_in_iterm2="idle", status="idle")
        self.core.note_hook_event(make_event("PermissionRequest", BACKGROUND_PROCESS_ID, sent_at=1.0))
        self.write_session_file(BACKGROUND_PROCESS_ID, {"kind": "bg", "jobId": JOB_ID, "status": "waiting", "waitingFor": "input needed"})
        self.assertEqual(self.publish().status, "asking")
        self.write_session_file(BACKGROUND_PROCESS_ID, {"kind": "bg", "jobId": JOB_ID, "status": "busy"})  # answered
        self.assertEqual(self.publish().status, "working")

    def test_its_status_is_tracked_though_the_tabs_own_process_is_the_job_in_front(self):
        self.publish()
        self.assertEqual(self.core.session_tracking_by_session_id["s1"]["status_value"], "working")
        self.write_session_file(BACKGROUND_PROCESS_ID, {"kind": "bg", "jobId": JOB_ID, "status": "waiting", "waitingFor": "input needed"})
        self.publish()
        self.assertEqual(self.core.session_tracking_by_session_id["s1"]["status_value"], "waiting")

    def test_the_tabs_agent_stays_its_own_process_while_no_running_background_session_is_named(self):
        for session_file_fields, running_process_ids in (
                ({"kind": "interactive", "status": "idle"}, {TAB_PROCESS_ID, BACKGROUND_PROCESS_ID}),  # sent nothing to the background
                ({"kind": "interactive", "status": "idle", "parkedJobId": JOB_ID}, {TAB_PROCESS_ID}),  # the background session ended
                ({"kind": "interactive", "status": "idle", "parkedJobId": "a9a98ff1"}, {TAB_PROCESS_ID, BACKGROUND_PROCESS_ID})):
            with self.subTest(session_file_fields=session_file_fields, running_process_ids=running_process_ids):
                self.write_session_file(TAB_PROCESS_ID, session_file_fields)
                self.running_process_ids = running_process_ids
                row = self.publish()
                self.assertEqual(self.core.agent_sessions["s1"]["process_id"], TAB_PROCESS_ID)
                self.assertNotIn("process_id_that_shows_it", self.core.agent_sessions["s1"])
                self.assertTrue(row.can_be_paused_while_it_runs)


if __name__ == "__main__":
    unittest.main()
