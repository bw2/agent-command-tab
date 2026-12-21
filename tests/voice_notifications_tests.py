import os
import tempfile
import threading
import unittest
import unittest.mock

from agent_command_tab import kokoro_speech
from agent_command_tab.settings_store import DEFAULT_SETTINGS
from agent_command_tab.snapshot_data_classes import (AgentSessionEntry, ChildProcessEntry, ComputerSnapshot, MonitorEntry,
                                                     WindowEntry, build_tab_identity)
from agent_command_tab.voice_notifications import (LONGEST_SPOKEN_QUESTION_LENGTH, SECONDS_A_STATE_HOLDS_BEFORE_IT_IS_ANNOUNCED,
                                                   PendingVoiceAnnouncement, VoiceAnnouncementSpeaker,
                                                   add_announcements_of_state_changes, build_agent_session_entries_by_tab_identity,
                                                   build_announcement_text, build_commands_that_speak,
                                                   bring_tab_identities_with_voice_notifications_up_to_date,
                                                   change_voice_notifications_of_tabs, find_kind_of_state_change_to_announce,
                                                   make_tool_name_speakable, menu_item_turns_voice_notifications_on,
                                                   session_has_voice_notifications, take_announcements_that_are_due)
from condition_waiting import wait_until
from executable_script_writing import write_executable_script
from stand_in_app_controller_builders import make_stand_in_app_controller_with_real_methods

NOW = 1000.0


def tab(tab_id):
    """Returns the tab identity of an iTerm2 tab of that ID (snapshot_data_classes.build_tab_identity)."""
    return build_tab_identity("iTerm2", tab_id)


def make_entry(tab_id, status="idle", tab_title=None, **other_fields):
    return AgentSessionEntry(tab_id=tab_id, session_id=f"session-{tab_id}", tab_title=tab_title or f"tab {tab_id}",
                             tab_title_set_by_user=False, agent_session_name="", agent_tool_name="Claude Code",
                             working_folder="/tmp", status=status, tab_identity=other_fields.pop("tab_identity", tab(tab_id)),
                             **other_fields)


def make_snapshot(*entries, open_tab_identities=None, terminal_names_whose_open_tabs_are_known=("iTerm2", "tmux")):
    """Returns a snapshot with the entries in one window; every listed tab, and those of
    open_tab_identities (else none but the listed ones), are open, and every terminal was read."""
    window = WindowEntry("w1", "window", False, (0, 0, 800, 600), len(entries), tuple(entries))
    monitor = MonitorEntry("1", "Built-in", (0, 0, 2000, 1300), (0, 0, 2000, 1260), (window,))
    return ComputerSnapshot("c", "Test Mac", NOW, (monitor,),
                            open_tab_identities=tuple(open_tab_identities if open_tab_identities is not None
                                                      else [entry.tab_identity for entry in entries]),
                            terminal_names_whose_open_tabs_are_known=terminal_names_whose_open_tabs_are_known)


def make_settings(voice_notifications, tab_identities=()):
    return dict(DEFAULT_SETTINGS, voice_notifications=voice_notifications, tab_identities_with_voice_notifications=list(tab_identities))


class WhichSessionsHaveVoiceNotificationsTests(unittest.TestCase):
    def test_each_choice(self):
        self.assertFalse(session_has_voice_notifications(make_settings("off", [tab("1")]), tab("1")))
        self.assertTrue(session_has_voice_notifications(make_settings("selected_sessions", [tab("1")]), tab("1")))
        self.assertFalse(session_has_voice_notifications(make_settings("selected_sessions", [tab("1")]), tab("2")))
        self.assertTrue(session_has_voice_notifications(make_settings("all_sessions"), tab("2")))

    def test_all_sessions_adds_every_listed_tab_and_closed_tabs_are_forgotten(self):
        snapshot = make_snapshot(make_entry("1"), make_entry("2"), open_tab_identities=[tab("1"), tab("2"), tab("7")])
        # 9 closed; 7 runs no agent now, but is open.
        self.assertEqual(bring_tab_identities_with_voice_notifications_up_to_date(
            make_settings("all_sessions", [tab("7"), tab("9")]), snapshot)["tab_identities_with_voice_notifications"],
            [tab("7"), tab("1"), tab("2")])
        # Selected sessions adds none.
        self.assertEqual(bring_tab_identities_with_voice_notifications_up_to_date(
            make_settings("selected_sessions", [tab("1"), tab("9")]), snapshot)["tab_identities_with_voice_notifications"],
            [tab("1")])

    def test_unchanged_settings_come_back_as_they_are(self):
        settings = make_settings("selected_sessions", [tab("1")])
        self.assertIs(bring_tab_identities_with_voice_notifications_up_to_date(settings, make_snapshot(make_entry("1"))), settings)
        self.assertIs(bring_tab_identities_with_voice_notifications_up_to_date(settings, None), settings)

    def test_only_the_tabs_of_a_terminal_whose_open_tabs_are_known_are_forgotten(self):
        tmux_tab = build_tab_identity("tmux", "@0", "1797878943")
        settings = make_settings("selected_sessions", [tab("1"), tmux_tab])
        # iTerm2 not read (not connected yet, or its Python API off): its tab is kept; tmux's closed one isn't.
        self.assertEqual(bring_tab_identities_with_voice_notifications_up_to_date(settings, make_snapshot(
            terminal_names_whose_open_tabs_are_known=("tmux",)))["tab_identities_with_voice_notifications"], [tab("1")])
        # Nothing read: nothing forgotten. Every terminal read, with no tab open (the last tab closed): all forgotten.
        self.assertIs(bring_tab_identities_with_voice_notifications_up_to_date(settings, make_snapshot(
            terminal_names_whose_open_tabs_are_known=())), settings)
        self.assertEqual(bring_tab_identities_with_voice_notifications_up_to_date(settings, make_snapshot())
                         ["tab_identities_with_voice_notifications"], [])

    def test_a_new_tmux_server_giving_a_window_id_out_again_gets_no_voice_notifications_of_the_old_one(self):
        old_window = build_tab_identity("tmux", "@0", "1797878943")
        new_window = make_entry("@0", tab_identity=build_tab_identity("tmux", "@0", "1797879999"))
        settings = make_settings("selected_sessions", [old_window])
        self.assertFalse(session_has_voice_notifications(settings, new_window.tab_identity))
        self.assertEqual(bring_tab_identities_with_voice_notifications_up_to_date(settings, make_snapshot(new_window))
                         ["tab_identities_with_voice_notifications"], [])


class TurningVoiceNotificationsOnAndOffTests(unittest.TestCase):
    def test_the_menu_item_enables_while_one_of_the_tabs_has_them_off(self):
        settings = make_settings("selected_sessions", [tab("1")])
        self.assertFalse(menu_item_turns_voice_notifications_on(settings, [tab("1")]))
        self.assertTrue(menu_item_turns_voice_notifications_on(settings, [tab("1"), tab("2")]))
        self.assertTrue(menu_item_turns_voice_notifications_on(make_settings("off", [tab("1")]), [tab("1")]))
        self.assertFalse(menu_item_turns_voice_notifications_on(make_settings("all_sessions"), [tab("1"), tab("2")]))

    def test_with_selected_sessions_tabs_are_added_and_taken_out(self):
        settings = make_settings("selected_sessions", [tab("1")])
        self.assertEqual(change_voice_notifications_of_tabs(settings, [tab("2"), tab("1")], True, None)
                         ["tab_identities_with_voice_notifications"], [tab("1"), tab("2")])
        self.assertEqual(change_voice_notifications_of_tabs(settings, [tab("1")], False, None),
                         make_settings("selected_sessions", []))

    def test_enabling_from_off_turns_on_only_those_tabs(self):
        self.assertEqual(change_voice_notifications_of_tabs(make_settings("off", [tab("5")]), [tab("1"), tab("2")], True, None),
                         make_settings("selected_sessions", [tab("1"), tab("2")]))

    def test_disabling_from_all_sessions_keeps_every_other_listed_tab_on(self):
        snapshot = make_snapshot(make_entry("1"), make_entry("2"), make_entry("3"))
        self.assertEqual(change_voice_notifications_of_tabs(make_settings("all_sessions", [tab("1")]), [tab("2")], False, snapshot),
                         make_settings("selected_sessions", [tab("1"), tab("3")]))

    def test_what_changes_nothing_gives_the_same_settings(self):
        for settings, turn_on in ((make_settings("all_sessions"), True), (make_settings("off"), False)):
            self.assertIs(change_voice_notifications_of_tabs(settings, [tab("1")], turn_on, None), settings)


class WhichStateChangesAreAnnouncedTests(unittest.TestCase):
    def test_a_question_and_a_finished_turn(self):
        self.assertEqual(find_kind_of_state_change_to_announce(make_entry("1", "working"), make_entry("1", "asking")), "question")
        self.assertEqual(find_kind_of_state_change_to_announce(make_entry("1", "working"), make_entry("1", "done")), "finished")
        self.assertEqual(find_kind_of_state_change_to_announce(make_entry("1", "background"), make_entry("1", "done")), "finished")
        # Still asking, idle (the turn ended in front of the user), and done from no work: nothing.
        self.assertIsNone(find_kind_of_state_change_to_announce(make_entry("1", "asking"), make_entry("1", "asking")))
        self.assertIsNone(find_kind_of_state_change_to_announce(make_entry("1", "working"), make_entry("1", "idle")))
        self.assertIsNone(find_kind_of_state_change_to_announce(make_entry("1", "idle"), make_entry("1", "done")))

    def test_the_end_of_the_background_work_of_a_turn_already_seen_is_a_finish(self):
        # Seen when the turn ended, so "background" and then "idle" rather than "done".
        self.assertEqual(find_kind_of_state_change_to_announce(make_entry("1", "background"), make_entry("1", "idle")), "finished")
        finish = PendingVoiceAnnouncement(tab("1"), "finished", NOW, NOW + SECONDS_A_STATE_HOLDS_BEFORE_IT_IS_ANNOUNCED)
        settings = make_settings("all_sessions")
        self.assertEqual(take_announcements_that_are_due([finish], make_snapshot(make_entry("1", "idle", "Build", last_time_tab_was_seen=NOW - 60)),
                                                         settings, finish.due_at)[0], ["The Build session has finished"])
        # Looked at during the wait: nothing to say.
        self.assertEqual(take_announcements_that_are_due([finish], make_snapshot(make_entry("1", "idle", "Build", last_time_tab_was_seen=NOW + 1)),
                                                         settings, finish.due_at)[0], [])

    def test_a_session_finishes_once_its_background_work_is_over_too(self):
        background_shell = ChildProcessEntry(55, "npm run dev", NOW - 60, True, None, None)
        done_with_a_background_shell = make_entry("1", "done", child_processes=(background_shell,))
        done_with_a_background_task = make_entry("1", "done", background_task_count=1)
        for done_with_background_work in (done_with_a_background_shell, done_with_a_background_task):
            self.assertIsNone(find_kind_of_state_change_to_announce(make_entry("1", "working"), done_with_background_work))
            self.assertEqual(find_kind_of_state_change_to_announce(done_with_background_work, make_entry("1", "done")), "finished")

    def test_changes_become_pending_announcements_unless_the_tab_is_in_front(self):
        previous_entries_by_tab_identity = build_agent_session_entries_by_tab_identity(make_snapshot(
            make_entry("1", "working"), make_entry("2", "working"), make_entry("3", "working")))
        snapshot = make_snapshot(make_entry("1", "asking"), make_entry("2", "done", is_in_front=True), make_entry("3", "done"),
                                 make_entry("4", "asking"))  # 4 is new: no change to announce
        self.assertEqual(add_announcements_of_state_changes([], previous_entries_by_tab_identity, snapshot, NOW), [
            PendingVoiceAnnouncement(tab("1"), "question", NOW, NOW + SECONDS_A_STATE_HOLDS_BEFORE_IT_IS_ANNOUNCED),
            PendingVoiceAnnouncement(tab("3"), "finished", NOW, NOW + SECONDS_A_STATE_HOLDS_BEFORE_IT_IS_ANNOUNCED)])

    def test_a_question_asked_again_during_the_wait_is_announced_once(self):
        earlier_announcement = PendingVoiceAnnouncement(tab("1"), "question", NOW - 2, NOW + 1)
        previous_entries_by_tab_identity = build_agent_session_entries_by_tab_identity(make_snapshot(make_entry("1", "working")))
        self.assertEqual(add_announcements_of_state_changes([earlier_announcement], previous_entries_by_tab_identity,
                                                            make_snapshot(make_entry("1", "asking")), NOW + 2),
                         [PendingVoiceAnnouncement(tab("1"), "question", NOW + 2, NOW + 2 + SECONDS_A_STATE_HOLDS_BEFORE_IT_IS_ANNOUNCED)])


class AnnouncementsThatAreDueTests(unittest.TestCase):
    def test_a_due_announcement_is_spoken_only_while_it_still_holds(self):
        pending_announcements = [PendingVoiceAnnouncement(tab(tab_id), kind, NOW - 3, NOW) for tab_id, kind in (
            ("1", "question"), ("2", "question"), ("3", "finished"), ("4", "finished"), ("5", "question"), ("6", "question"))]
        later_announcement = PendingVoiceAnnouncement(tab("1"), "finished", NOW - 2, NOW + 1)
        snapshot = make_snapshot(
            make_entry("1", "asking", "Planning"),
            make_entry("2", "working"),  # the prompt was answered during the wait
            make_entry("3", "done", "Review"),
            make_entry("4", "done", is_in_front=True),  # its tab came to the front
            make_entry("5", "asking"))  # voice notifications are off for it; 6 has closed
        settings = make_settings("selected_sessions", [tab(tab_id) for tab_id in ("1", "2", "3", "4", "6")])
        self.assertEqual(take_announcements_that_are_due(pending_announcements + [later_announcement], snapshot, settings, NOW),
                         (["The Planning session has a question", "The Review session has finished"], [later_announcement]))


class AnnouncementTextTests(unittest.TestCase):
    def test_what_is_said(self):
        self.assertEqual(build_announcement_text(make_entry("1", "done", "Planning"), "finished"),
                         "The Planning session has finished")
        self.assertEqual(build_announcement_text(make_entry("1", "asking", "Planning", question_text="Which color?"), "question"),
                         "The Planning session has a question: Which color?")
        self.assertEqual(build_announcement_text(
            make_entry("1", "asking", "Planning", tool_the_permission_prompt_is_for="mcp__plugin_exa_exa__web_fetch_exa"),
            "question"), "The Planning session is asking for permission to use web fetch exa")
        self.assertEqual(build_announcement_text(make_entry("1", "asking", "Planning"), "question"),
                         "The Planning session has a question")

    def test_a_long_question_is_cut_at_a_space(self):
        long_question = "word " * 200
        text = build_announcement_text(make_entry("1", "asking", "Planning", question_text=long_question), "question")
        spoken_question = text.split(": ", 1)[1]
        self.assertLessEqual(len(spoken_question), LONGEST_SPOKEN_QUESTION_LENGTH)
        self.assertTrue(spoken_question.endswith("word"))

    def test_tool_names(self):
        self.assertEqual(make_tool_name_speakable("Bash"), "Bash")
        self.assertEqual(make_tool_name_speakable("web_search"), "web search")


class AppControllerVoiceNotificationsTests(unittest.TestCase):
    def make_app_controller(self, settings):
        return make_stand_in_app_controller_with_real_methods(
            ["follow_the_snapshot_with_voice_notifications", "speak_voice_announcements_that_are_due"],
            settings=settings, latest_snapshot_lock=threading.Lock(), latest_snapshot=None,
            agent_session_entries_by_tab_identity_in_the_last_snapshot={}, pending_voice_announcements=[])

    def deliver(self, app_controller, snapshot, now):
        app_controller.latest_snapshot = snapshot
        with unittest.mock.patch("agent_command_tab.app_controller.time") as time_module:
            time_module.time.return_value = now
            app_controller.follow_the_snapshot_with_voice_notifications(snapshot)

    def speak_what_is_due(self, app_controller, now):
        with unittest.mock.patch("agent_command_tab.app_controller.time") as time_module:
            time_module.time.return_value = now
            app_controller.speak_voice_announcements_that_are_due()

    def test_a_question_is_spoken_once_it_has_held_and_a_check_is_scheduled_for_then(self):
        app_controller = self.make_app_controller(make_settings("selected_sessions", [tab("1")]))
        with unittest.mock.patch("agent_command_tab.app_controller.AppHelper.callLater") as call_later:
            self.deliver(app_controller, make_snapshot(make_entry("1", "working", "Planning")), NOW)
            self.assertEqual(call_later.call_count, 0)
            self.deliver(app_controller, make_snapshot(make_entry("1", "asking", "Planning", question_text="Which color?")), NOW + 1)
            self.assertEqual(call_later.call_args.args,
                             (SECONDS_A_STATE_HOLDS_BEFORE_IT_IS_ANNOUNCED + 0.1, app_controller.speak_voice_announcements_that_are_due))
        self.speak_what_is_due(app_controller, NOW + 2)  # too soon
        self.assertEqual(app_controller.voice_announcement_speaker.speak.call_count, 0)
        self.speak_what_is_due(app_controller, NOW + 1 + SECONDS_A_STATE_HOLDS_BEFORE_IT_IS_ANNOUNCED)
        app_controller.voice_announcement_speaker.speak.assert_called_once_with(
            "The Planning session has a question: Which color?", "af_heart")
        self.assertEqual(app_controller.pending_voice_announcements, [])
        app_controller.settings_changed.assert_not_called()

    def test_a_question_asked_again_during_the_wait_gets_a_check_of_its_own(self):
        app_controller = self.make_app_controller(make_settings("selected_sessions", [tab("1")]))
        with unittest.mock.patch("agent_command_tab.app_controller.AppHelper.callLater") as call_later:
            for seconds_later, status in ((0, "working"), (1, "asking"), (2, "working"), (3, "asking")):
                self.deliver(app_controller, make_snapshot(make_entry("1", status, "Planning")), NOW + seconds_later)
        self.assertEqual(call_later.call_count, 2)  # one for each question; the second replaced the first
        self.speak_what_is_due(app_controller, NOW + 1 + SECONDS_A_STATE_HOLDS_BEFORE_IT_IS_ANNOUNCED + 0.1)  # the first check
        self.assertEqual(app_controller.voice_announcement_speaker.speak.call_count, 0)
        self.speak_what_is_due(app_controller, NOW + 3 + SECONDS_A_STATE_HOLDS_BEFORE_IT_IS_ANNOUNCED + 0.1)  # the second
        app_controller.voice_announcement_speaker.speak.assert_called_once_with("The Planning session has a question", "af_heart")

    def test_with_all_sessions_a_new_tab_is_added_to_the_settings(self):
        app_controller = self.make_app_controller(make_settings("all_sessions", [tab("1")]))
        with unittest.mock.patch("agent_command_tab.app_controller.AppHelper.callLater"):
            self.deliver(app_controller, make_snapshot(make_entry("1"), make_entry("2")), NOW)
        app_controller.settings_changed.assert_called_once_with(make_settings("all_sessions", [tab("1"), tab("2")]))


class SpeakingCommandsTests(unittest.TestCase):
    def test_a_kokoro_voice_speaks_all_the_texts_in_one_helper_process_once_its_files_are_downloaded(self):
        texts = ["The Planning session has finished", "The Review session has a question: Which\ncolor?"]
        [(command, input_bytes, text_count)] = build_commands_that_speak(texts, "bf_emma", "/kokoro", True)
        self.assertEqual(command[1:], ["-E", os.path.abspath(kokoro_speech.__file__), "/kokoro/kokoro-v1.0.onnx",
                                       "/kokoro/voices-v1.0.bin", "bf_emma"])
        self.assertEqual((input_bytes, text_count),
                         (b"The Planning session has finished\nThe Review session has a question: Which color?", 2))

    def test_say_speaks_each_text_with_the_macos_voice_or_until_kokoro_can_speak(self):
        for voice_name, kokoro_can_speak in (("macos_system_voice", True), ("af_heart", False)):
            self.assertEqual(build_commands_that_speak(["One", "Two"], voice_name, "/kokoro", kokoro_can_speak),
                             [(["/usr/bin/say"], b"One", 1), (["/usr/bin/say"], b"Two", 1)])


class VoiceAnnouncementSpeakerTests(unittest.TestCase):
    def test_each_text_is_spoken_in_turn_through_stdin_in_the_voice_it_was_queued_with(self):
        with tempfile.TemporaryDirectory() as folder:
            spoken_texts_path = os.path.join(folder, "spoken.txt")
            stand_in_say = write_executable_script(folder, "say", f"#!/bin/sh\necho \"$1: $(cat)\" >> {spoken_texts_path}\n")
            # The stand-in `say` writes the voice, which this test passes as its argument, before each text.
            speaker = VoiceAnnouncementSpeaker(lambda texts, voice_name: [
                ([stand_in_say, voice_name], input_bytes, text_count)
                for _, input_bytes, text_count in build_commands_that_speak(texts, "macos_system_voice", folder, False, stand_in_say)])
            speaker.speak("-v is not an option here", "af_heart")
            speaker.speak("This is the Emma voice", "bf_emma")
            speaker.speak("This is the George voice", "bm_george")

            def read_spoken_texts():
                if not os.path.exists(spoken_texts_path):
                    return ""
                with open(spoken_texts_path) as spoken_texts_file:
                    return spoken_texts_file.read()
            self.assertTrue(wait_until(lambda: read_spoken_texts().count("\n") == 3))
            self.assertEqual(read_spoken_texts(), "af_heart: -v is not an option here\nbf_emma: This is the Emma voice\n"
                                                  "bm_george: This is the George voice\n")


if __name__ == "__main__":
    unittest.main()
