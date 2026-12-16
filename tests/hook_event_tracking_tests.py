"""What the app's hooks report about each agent process (hook_event_tracking): which agent sent an
event, whether its session ended normally, and Claude Code's background shells and agents."""

import unittest

from agent_command_tab.hook_event_tracking import (apply_hook_event, find_agent_process_id_of_hook_event,
                                                   find_status_value_the_hooks_report,
                                                   find_when_the_hooks_ended_the_turn,
                                                   hooks_report_no_prompt_since_the_agent_started,
                                                   hooks_report_the_last_turn_failed,
                                                   list_background_task_ids_known_so_far,
                                                   list_reported_background_task_ids_still_running,
                                                   list_reported_shells_a_reading_can_check)
import hook_event_builders


def make_event_of_process_101_sent_at(hook_event_name, sent_at, **fields):
    """Returns hook_event_builders' event, sent at sent_at by one agent process (101)."""
    return hook_event_builders.make_event(hook_event_name, 101, sent_at=sent_at, **fields)


def apply_events(*events):
    hook_state = None
    for event in events:
        hook_state = apply_hook_event(hook_state, event)
    return hook_state


class FindAgentProcessIdOfHookEventTests(unittest.TestCase):
    def test_the_nearest_process_above_the_shell_the_hook_runs_in(self):
        # Claude Code runs its hooks in a shell; its executable is named after its version.
        self.assertEqual(find_agent_process_id_of_hook_event([[27904, "sh"], [27902, "2.1.311"], [3358, "bash"]]), 27902)
        self.assertEqual(find_agent_process_id_of_hook_event([[501, "codex"], [500, "zsh"]]), 501)  # run directly

    def test_an_agent_run_inside_a_tabs_agent_is_its_own(self):
        # A `claude -p` that the tab's Claude Code started through its shell tool.
        self.assertEqual(find_agent_process_id_of_hook_event(
            [[700, "sh"], [650, "2.1.311"], [640, "bash"], [600, "2.1.311"], [3358, "bash"]]), 650)

    def test_an_agent_program_below_its_node_launcher_counts_as_the_launcher(self):
        # As Codex's npm package starts its program.
        self.assertEqual(find_agent_process_id_of_hook_event([[801, "sh"], [800, "codex"], [799, "node"], [700, "zsh"]]), 799)
        # A `codex exec` the tab's Codex started through a shell is its own.
        self.assertEqual(find_agent_process_id_of_hook_event([[901, "codex"], [900, "zsh"], [800, "codex"]]), 901)

    def test_none_without_a_process_above_the_shells(self):
        self.assertIsNone(find_agent_process_id_of_hook_event([[1, "sh"]]))
        self.assertIsNone(find_agent_process_id_of_hook_event([]))


class ApplyHookEventTests(unittest.TestCase):
    def test_no_prompt_since_the_start_until_the_first_one(self):
        started = apply_events(make_event_of_process_101_sent_at("SessionStart", 1.0, source="startup"))
        self.assertTrue(hooks_report_no_prompt_since_the_agent_started(started))
        # A /clear before the first prompt keeps it; a prompt ends it, also after a later /clear.
        cleared = apply_hook_event(started, make_event_of_process_101_sent_at("SessionStart", 2.0, source="clear"))
        self.assertTrue(hooks_report_no_prompt_since_the_agent_started(cleared))
        prompted = apply_hook_event(cleared, make_event_of_process_101_sent_at("UserPromptSubmit", 3.0))
        self.assertFalse(hooks_report_no_prompt_since_the_agent_started(prompted))
        self.assertFalse(hooks_report_no_prompt_since_the_agent_started(apply_hook_event(prompted, make_event_of_process_101_sent_at("SessionStart", 4.0, source="clear"))))
        # Not without the start (a resumed conversation, or a state from before starts were recorded).
        self.assertFalse(hooks_report_no_prompt_since_the_agent_started(apply_events(make_event_of_process_101_sent_at("SessionStart", 1.0, source="resume"))))
        self.assertFalse(hooks_report_no_prompt_since_the_agent_started(apply_events(make_event_of_process_101_sent_at("Stop", 1.0))))
        self.assertFalse(hooks_report_no_prompt_since_the_agent_started(None))

    def test_a_normal_session_end_is_kept_but_clear_goes_on(self):
        hook_state = apply_events(make_event_of_process_101_sent_at("SessionStart", 1.0, source="startup"))
        self.assertIsNone(hook_state["session_ended_at"])
        self.assertIsNone(apply_hook_event(hook_state, make_event_of_process_101_sent_at("SessionEnd", 2.0, reason="clear"))["session_ended_at"])
        self.assertEqual(apply_hook_event(hook_state, make_event_of_process_101_sent_at("SessionEnd", 3.0, reason="prompt_input_exit"))["session_ended_at"], 3.0)
        self.assertEqual(apply_hook_event(hook_state, make_event_of_process_101_sent_at("SessionEnd", 3.0))["session_ended_at"], 3.0)  # without a reason

    def test_background_tasks_follow_launches_ends_and_turn_end_lists(self):
        # As Claude Code 2.1.311 sent them: a background shell and a background agent start, the
        # agent ends while its list still has the shell running, then a turn end lists the shell completed.
        hook_state = apply_events(
            make_event_of_process_101_sent_at("SessionStart", 1.0, source="startup"),
            make_event_of_process_101_sent_at("PostToolUse", 2.0, background_task_launched_id="bs6"),
            make_event_of_process_101_sent_at("PostToolUse", 3.0, background_task_launched_id="a34"))
        self.assertEqual(hook_state["background_task_ids"], {"bs6", "a34"})
        hook_state = apply_hook_event(hook_state, make_event_of_process_101_sent_at("SubagentStop", 4.0, agent_id="a34", background_tasks=[
            {"id": "bs6", "status": "running"}, {"id": "a34", "status": "running"}]))
        self.assertEqual(hook_state["background_task_ids"], {"bs6"})  # its own list still had it running
        hook_state = apply_hook_event(hook_state, make_event_of_process_101_sent_at("Stop", 5.0, background_tasks=[{"id": "bs6", "status": "completed"}]))
        self.assertEqual(hook_state["background_task_ids"], set())

    def test_teammates_are_left_out_of_the_background_tasks(self):
        # As Claude Code 2.1.316 listed them: teammates that had finished their work
        # and waited for messages were still "running", next to a running shell and subagent.
        hook_state = apply_events(make_event_of_process_101_sent_at("SessionStart", 1.0, source="startup"), make_event_of_process_101_sent_at("Stop", 2.0, background_tasks=[
            {"id": "t42fbo1j9", "type": "teammate", "status": "running"},
            {"id": "a38b5b409", "type": "subagent", "status": "running"},
            {"id": "bh911cra4", "type": "shell", "status": "running"}]))
        self.assertEqual(hook_state["background_task_ids"], {"a38b5b409", "bh911cra4"})

    def test_a_reported_shell_still_runs_only_while_a_shell_below_the_agent_writes_to_its_task_file(self):
        hook_state = apply_events(make_event_of_process_101_sent_at("SessionStart", 1.0, source="startup"), make_event_of_process_101_sent_at("Stop", 2.0, background_tasks=[
            {"id": "b2", "type": "shell", "status": "running"}, {"id": "b3", "type": "shell", "status": "running"},
            {"id": "b4", "type": "shell", "status": "completed"}, {"id": "a1", "type": "subagent", "status": "running"}]))
        self.assertEqual(hook_state["background_shells_reported_at_by_task_id"], {"b2": 2.0, "b3": 2.0})
        every_task_id = {"b2", "b3", "a1"}
        # Not read yet, or a shell runs whose task isn't known: every one counts.
        self.assertEqual(list_reported_background_task_ids_still_running(hook_state, None, 0, 9.0), every_task_id)
        self.assertEqual(list_reported_background_task_ids_still_running(hook_state, (), 0, 3.9), every_task_id)  # read too soon
        self.assertEqual(list_reported_background_task_ids_still_running(hook_state, ("b2", "b7"), 0, 4.0), {"b2", "a1"})
        self.assertEqual(list_reported_background_task_ids_still_running(hook_state, (), 0, 4.0), {"a1"})  # a subagent has no shell

    def test_a_monitor_listed_as_a_shell_counts_while_a_monitor_shell_runs(self):
        # As Claude Code 2.1.316 listed two Monitor tasks, next to a background shell.
        hook_state = apply_events(make_event_of_process_101_sent_at("SessionStart", 1.0, source="startup"), make_event_of_process_101_sent_at("Stop", 2.0, background_tasks=[
            {"id": "bn1eiejdt", "type": "shell", "status": "running"}, {"id": "b2h6kc8nt", "type": "shell", "status": "running"},
            {"id": "b3", "type": "shell", "status": "running"}]))
        self.assertEqual(list_reported_background_task_ids_still_running(hook_state, ("b3",), 2, 4.0), {"bn1eiejdt", "b2h6kc8nt", "b3"})
        # One monitor ended, and so did the background shell: one of the three still counts.
        self.assertEqual(list_reported_background_task_ids_still_running(hook_state, (), 1, 4.0), {"b2h6kc8nt"})
        self.assertEqual(list_reported_background_task_ids_still_running(hook_state, (), 0, 4.0), set())
        # More Monitor shells than shells found ended (one started after the list) keep them all.
        self.assertEqual(list_reported_background_task_ids_still_running(hook_state, ("b3",), 3, 4.0), {"bn1eiejdt", "b2h6kc8nt", "b3"})

    def test_a_shell_started_after_the_list_is_checked_from_its_own_start(self):
        # No list follows its start (a turn ended with Esc sends no Stop).
        hook_state = apply_events(
            make_event_of_process_101_sent_at("SessionStart", 1.0, source="startup"),
            make_event_of_process_101_sent_at("Stop", 2.0, background_tasks=[{"id": "b1", "type": "shell", "status": "running"}]),
            make_event_of_process_101_sent_at("PostToolUse", 10.0, background_task_launched_id="b2", background_task_launched_type="shell"),
            make_event_of_process_101_sent_at("PostToolUse", 10.5, background_task_launched_id="a2", background_task_launched_type="subagent"))
        self.assertEqual(hook_state["background_shells_reported_at_by_task_id"], {"b1": 2.0, "b2": 10.0})
        self.assertEqual(list_reported_background_task_ids_still_running(hook_state, (), 0, 11.0), {"b2", "a2"})  # b2 not readable yet
        self.assertEqual(list_reported_background_task_ids_still_running(hook_state, (), 0, 12.0), {"a2"})
        self.assertEqual(list_reported_background_task_ids_still_running(hook_state, ("b2",), 0, 12.0), {"b2", "a2"})

    def test_background_tasks_are_unknown_until_a_new_start_or_a_list(self):
        # The app started while the session already ran: what it runs isn't known yet.
        hook_state = apply_events(make_event_of_process_101_sent_at("SessionStart", 1.0, source="clear"))
        self.assertIsNone(hook_state["background_task_ids"])
        # A launch doesn't make it known: others may run (the process tree goes on counting them).
        hook_state = apply_hook_event(hook_state, make_event_of_process_101_sent_at("PostToolUse", 1.5, background_task_launched_id="b9"))
        self.assertIsNone(hook_state["background_task_ids"])
        hook_state = apply_hook_event(hook_state, make_event_of_process_101_sent_at("Stop", 2.0, background_tasks=[{"id": "a1", "status": "running"}]))
        self.assertEqual(hook_state["background_task_ids"], {"a1"})

    def test_a_background_shell_whose_start_was_reported_is_known_before_the_list_is(self):
        self.assertEqual(list_background_task_ids_known_so_far(None), set())  # no event yet
        # A process started to go on with an earlier conversation: what else it runs isn't known.
        hook_state = apply_events(
            make_event_of_process_101_sent_at("SessionStart", 1.0, source="resume"),
            make_event_of_process_101_sent_at("PostToolUse", 1.5, background_task_launched_id="b9", background_task_launched_type="shell"),
            make_event_of_process_101_sent_at("PostToolUse", 1.6, background_task_launched_id="a2", background_task_launched_type="subagent"))
        self.assertIsNone(hook_state["background_task_ids"])
        self.assertEqual(list_background_task_ids_known_so_far(hook_state), {"b9"})  # a subagent has no shell to tell by
        self.assertEqual(list_reported_shells_a_reading_can_check(hook_state, 9.0), set())  # none counts as ended while the list isn't known
        # The list of the turn's end takes over: b9 ended before it.
        hook_state = apply_hook_event(hook_state, make_event_of_process_101_sent_at("Stop", 2.0, background_tasks=[
            {"id": "b3", "type": "shell", "status": "running"}, {"id": "a2", "type": "subagent", "status": "running"}]))
        self.assertEqual(list_background_task_ids_known_so_far(hook_state), {"b3", "a2"})
        # A shell started after the list is in both.
        hook_state = apply_hook_event(hook_state, make_event_of_process_101_sent_at(
            "PostToolUse", 3.0, background_task_launched_id="b4", background_task_launched_type="shell"))
        self.assertEqual((hook_state["background_task_ids"], list_background_task_ids_known_so_far(hook_state)),
                         ({"b3", "a2", "b4"}, {"b3", "a2", "b4"}))

    def test_resume_or_a_new_session_in_the_same_process_isnt_its_end(self):
        hook_state = apply_events(make_event_of_process_101_sent_at("SessionStart", 1.0, source="startup"), make_event_of_process_101_sent_at("SessionEnd", 2.0, reason="resume"))
        self.assertIsNone(hook_state["session_ended_at"])  # Claude Code's /resume goes on in the same process
        hook_state = apply_events(make_event_of_process_101_sent_at("SessionEnd", 3.0, reason="other"), make_event_of_process_101_sent_at("SessionStart", 4.0, source="resume"))
        self.assertIsNone(hook_state["session_ended_at"])


class TurnEndTests(unittest.TestCase):
    def test_a_turn_end_counts_until_a_later_prompt_or_status_value(self):
        hook_state = apply_events(make_event_of_process_101_sent_at("UserPromptSubmit", 10.0), make_event_of_process_101_sent_at("Stop", 20.0))
        self.assertEqual(find_when_the_hooks_ended_the_turn(hook_state, 10.5), 20.0)  # iTerm2 still says what it said at 10.5
        self.assertIsNone(find_when_the_hooks_ended_the_turn(hook_state, 21.0))  # iTerm2 set a value since
        self.assertIsNone(find_when_the_hooks_ended_the_turn(apply_hook_event(hook_state, make_event_of_process_101_sent_at("UserPromptSubmit", 30.0)), 10.5))
        self.assertIsNone(find_when_the_hooks_ended_the_turn(apply_events(make_event_of_process_101_sent_at("UserPromptSubmit", 10.0)), 5.0))
        self.assertIsNone(find_when_the_hooks_ended_the_turn(None, 5.0))

    def test_a_tool_call_of_the_main_agent_after_the_stop_shows_the_turn_going_on(self):
        # Another Stop hook (Claude Code's goal feature) blocked the Stop, and the turn runs a command.
        hook_state = apply_events(make_event_of_process_101_sent_at("UserPromptSubmit", 10.0), make_event_of_process_101_sent_at("PostToolUse", 15.0), make_event_of_process_101_sent_at("Stop", 20.0))
        self.assertEqual(find_when_the_hooks_ended_the_turn(hook_state, 10.5), 20.0)  # its tool call came before the Stop
        # A background agent's tool calls carry its agent_id, so they don't count; the main agent's do.
        self.assertEqual(find_when_the_hooks_ended_the_turn(
            apply_hook_event(hook_state, make_event_of_process_101_sent_at("PreToolUse", 25.0, agent_id="a34")), 10.5), 20.0)
        hook_state = apply_hook_event(hook_state, make_event_of_process_101_sent_at("PreToolUse", 25.0))
        self.assertIsNone(find_when_the_hooks_ended_the_turn(hook_state, 10.5))
        self.assertEqual(find_when_the_hooks_ended_the_turn(apply_hook_event(hook_state, make_event_of_process_101_sent_at("Stop", 30.0)), 10.5), 30.0)


class StatusValueTheHooksReportTests(unittest.TestCase):
    """The state of a turn as the agent's own hooks tell it: working from its prompt, waiting
    from a permission prompt or a question opening (PermissionRequest), nothing between turns."""

    def setUp(self):
        self.prompted = apply_events(make_event_of_process_101_sent_at("UserPromptSubmit", 10.0))
        # A command that needs permission: its PreToolUse, then the prompt opening.
        self.permission_prompt_open = apply_events(
            make_event_of_process_101_sent_at("UserPromptSubmit", 10.0), make_event_of_process_101_sent_at("PreToolUse", 11.0),
            make_event_of_process_101_sent_at("PermissionRequest", 11.4))

    def test_working_from_the_prompt_until_the_turn_ends(self):
        self.assertEqual(find_status_value_the_hooks_report(self.prompted), ("working", 10.0))
        turn_ended = apply_hook_event(self.prompted, make_event_of_process_101_sent_at("Stop", 20.0))
        self.assertEqual(find_status_value_the_hooks_report(turn_ended), (None, None))
        self.assertEqual(find_status_value_the_hooks_report(
            apply_hook_event(turn_ended, make_event_of_process_101_sent_at("UserPromptSubmit", 30.0))), ("working", 30.0))
        self.assertEqual(find_status_value_the_hooks_report(None), (None, None))
        # Hooks that reported only a start, or a background agent's events, tell nothing of a turn.
        self.assertEqual(find_status_value_the_hooks_report(apply_events(
            make_event_of_process_101_sent_at("SessionStart", 5.0, source="startup"),
            make_event_of_process_101_sent_at("PreToolUse", 6.0, agent_id="a34"))), (None, None))

    def test_a_tool_call_of_the_main_agent_shows_the_turn_going_on(self):
        self.assertEqual(find_status_value_the_hooks_report(
            apply_hook_event(self.prompted, make_event_of_process_101_sent_at("PostToolUse", 15.0))), ("working", 15.0))
        # After a Stop that another Stop hook blocked, too.
        hook_state = apply_events(make_event_of_process_101_sent_at("UserPromptSubmit", 10.0), make_event_of_process_101_sent_at("Stop", 20.0),
                                  make_event_of_process_101_sent_at("PreToolUse", 25.0))
        self.assertEqual(find_status_value_the_hooks_report(hook_state), ("working", 25.0))
        self.assertEqual(find_status_value_the_hooks_report(
            apply_hook_event(hook_state, make_event_of_process_101_sent_at("Stop", 30.0))), (None, None))

    def test_waiting_from_a_dialog_opening_until_a_tool_call_the_next_prompt_or_the_turns_end(self):
        self.assertEqual(self.permission_prompt_open["last_dialog_opened_at"], 11.4)
        self.assertEqual(find_status_value_the_hooks_report(self.permission_prompt_open), ("waiting", 11.4))
        # Approved: the command ran. (A question answered: the PostToolUse of AskUserQuestion.)
        self.assertEqual(find_status_value_the_hooks_report(
            apply_hook_event(self.permission_prompt_open, make_event_of_process_101_sent_at("PostToolUse", 40.0))), ("working", 40.0))
        # Answered No or Esc, which no event tells: it stays until the next prompt.
        self.assertEqual(find_status_value_the_hooks_report(
            apply_hook_event(self.permission_prompt_open, make_event_of_process_101_sent_at("UserPromptSubmit", 60.0))), ("working", 60.0))
        # A tool the hooks report no calls of was approved, and the turn ended.
        self.assertEqual(find_status_value_the_hooks_report(
            apply_hook_event(self.permission_prompt_open, make_event_of_process_101_sent_at("Stop", 50.0))), (None, None))

    def test_a_dialog_counts_without_a_prompt_and_whichever_agent_it_is_of(self):
        # The hooks were installed during the turn, or a background agent asks: the dialog opens in the tab all the same.
        self.assertEqual(find_status_value_the_hooks_report(apply_events(
            make_event_of_process_101_sent_at("PermissionRequest", 11.4, agent_id="a34"))), ("waiting", 11.4))
        # The events are ordered by when they were sent, not by when they arrived: the PreToolUse sent before
        # the dialog opened doesn't close it.
        self.assertEqual(find_status_value_the_hooks_report(apply_events(
            make_event_of_process_101_sent_at("UserPromptSubmit", 10.0), make_event_of_process_101_sent_at("PermissionRequest", 11.4),
            make_event_of_process_101_sent_at("PreToolUse", 11.0))), ("waiting", 11.4))

    def test_a_turn_that_failed_is_over(self):
        self.assertEqual(find_status_value_the_hooks_report(
            apply_hook_event(self.permission_prompt_open, make_event_of_process_101_sent_at("StopFailure", 50.0, error="server_error"))),
            (None, None))

    def test_a_state_without_a_dialog_has_no_key_for_one(self):
        # hook_states_store loads only states with every key a first event gives, so those saved before stay loadable.
        self.assertNotIn("last_dialog_opened_at", self.prompted)


class FailedTurnTests(unittest.TestCase):
    """A turn that ended on an API error (Claude Code's StopFailure, with the kind of error)."""

    def setUp(self):
        self.failed = apply_events(make_event_of_process_101_sent_at("UserPromptSubmit", 10.0),
                                   make_event_of_process_101_sent_at("StopFailure", 20.0, error="server_error"))

    def test_a_failed_turn_is_kept_with_its_kind_of_error(self):
        self.assertTrue(hooks_report_the_last_turn_failed(self.failed))
        self.assertEqual((self.failed["last_turn_failed_at"], self.failed["last_turn_failure"]), (20.0, "server_error"))
        self.assertFalse(hooks_report_the_last_turn_failed(None))
        self.assertFalse(hooks_report_the_last_turn_failed(apply_events(make_event_of_process_101_sent_at("UserPromptSubmit", 10.0))))

    def test_it_counts_until_the_session_goes_on(self):
        for event_name, fields in (("UserPromptSubmit", {}), ("SessionStart", {"source": "clear"}), ("Stop", {}), ("PreToolUse", {})):
            hook_state = apply_hook_event(self.failed, make_event_of_process_101_sent_at(event_name, 30.0, **fields))
            self.assertFalse(hooks_report_the_last_turn_failed(hook_state), event_name)
            self.assertNotIn("last_turn_failure", hook_state, event_name)
        # A background agent's events, and the session's normal end, change nothing.
        for event_name, fields in (("PostToolUse", {"agent_id": "a34"}), ("SubagentStop", {"agent_id": "a34"}),
                                   ("SessionEnd", {"reason": "prompt_input_exit"})):
            self.assertTrue(hooks_report_the_last_turn_failed(
                apply_hook_event(self.failed, make_event_of_process_101_sent_at(event_name, 30.0, **fields))), event_name)

    def test_a_background_agents_failure_isnt_the_sessions(self):
        self.assertFalse(hooks_report_the_last_turn_failed(apply_events(
            make_event_of_process_101_sent_at("StopFailure", 20.0, error="server_error", agent_id="a34"))))

    def test_a_state_without_a_failed_turn_has_no_keys_for_one(self):
        # hook_states_store loads only states with every key a first event gives, so those saved before stay loadable.
        self.assertNotIn("last_turn_failed_at", apply_events(make_event_of_process_101_sent_at("UserPromptSubmit", 10.0)))


if __name__ == "__main__":
    unittest.main()
