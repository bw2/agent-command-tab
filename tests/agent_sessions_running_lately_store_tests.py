"""The record of the agent sessions running lately: its file, its updates (an update that finds every
agent ended at once leaves it as it was), and which of its sessions the app offers to restore."""

import json
import os
import tempfile
import unittest

from agent_command_tab.agent_sessions_running_lately_store import (build_record_entry, choose_record_entries_to_offer,
                                                                   group_record_entries_into_saved_windows,
                                                                   load_record_of_agent_sessions_running_lately,
                                                                   save_record_of_agent_sessions_running_lately,
                                                                   update_record_entries)
from saved_session_builders import build_saved_session_record, build_saved_window_record


def make_entry(conversation_id, agent_process_id, window_id="w1", saved_at=1.0, name=None):
    """An entry for an agent process that started at 100 + its ID, in window window_id."""
    saved_session = build_saved_session_record(conversation_id, "/p", f"session-{conversation_id}", name or conversation_id,
                                               saved_at=saved_at)
    return build_record_entry(build_saved_window_record([], window_id, window_id, (0, 0, 800, 600)), saved_session,
                              agent_process_id, 100.0 + agent_process_id)


def find_agent_processes(*entries):
    return {(entry["agent_process_id"], entry["agent_process_started_at"]) for entry in entries}


def list_conversation_ids(entries):
    return [entry["saved_session"]["conversation_id"] for entry in entries]


class RecordFileTests(unittest.TestCase):
    def test_entries_come_back_from_the_file_without_those_of_the_wrong_shape(self):
        with tempfile.TemporaryDirectory() as folder:
            file_path = os.path.join(folder, "agent_sessions_running_lately.json")
            self.assertEqual(load_record_of_agent_sessions_running_lately(file_path), [])  # no file yet
            entries = [make_entry("a", 1), make_entry("b", 2, window_id="w2")]
            save_record_of_agent_sessions_running_lately(file_path, entries)
            self.assertEqual(load_record_of_agent_sessions_running_lately(file_path), entries)
            with open(file_path, "w") as file:
                json.dump([entries[0], {"window": {}, "saved_session": None}, dict(entries[1], agent_process_id="2")], file)
            self.assertEqual(load_record_of_agent_sessions_running_lately(file_path), [entries[0]])
            with open(file_path, "w") as file:
                file.write("{not json")
            self.assertEqual(load_record_of_agent_sessions_running_lately(file_path), [])


class RecordUpdateTests(unittest.TestCase):
    def test_a_session_closed_while_others_run_leaves_the_record(self):
        a, b, c = make_entry("a", 1), make_entry("b", 2), make_entry("c", 3)
        self.assertEqual(update_record_entries([a, b, c], [a, c], find_agent_processes(a, c)), [a, c])

    def test_every_session_ending_at_once_leaves_the_record_as_it_was_until_an_agent_starts(self):
        # iTerm2 quitting ends all of its agents between two updates; the record keeps them.
        a, b = make_entry("a", 1), make_entry("b", 2)
        self.assertEqual(update_record_entries([a, b], [], set()), [a, b])
        # A new agent with no conversation yet changes nothing either.
        self.assertEqual(update_record_entries([a, b], [], {(9, 109.0)}), [a, b])
        # Once an agent with a conversation runs, the record lists only what runs.
        new = make_entry("new", 9)
        self.assertEqual(update_record_entries([a, b], [new], find_agent_processes(new)), [new])
        # An empty record stays empty.
        self.assertEqual(update_record_entries([], [], set()), [])

    def test_each_terminals_sessions_ending_at_once_stay_while_another_terminals_agent_runs_on(self):
        # iTerm2 quits while a tmux agent runs on: iTerm2's sessions stay, tmux's are brought up to date.
        a, b = make_entry("a", 1), make_entry("b", 2)
        c = dict(make_entry("c", 3), window=dict(make_entry("c", 3)["window"], terminal_name="tmux"))
        d = dict(make_entry("d", 4), window=dict(c["window"]))
        self.assertEqual(update_record_entries([a, b, c], [c, d], find_agent_processes(c, d)), [a, b, c, d])
        # Closing iTerm2 sessions one at a time still takes them out.
        self.assertEqual(update_record_entries([a, b, c], [b, c], find_agent_processes(b, c)), [b, c])

    def test_an_agent_whose_conversation_wasnt_found_this_time_keeps_its_entry(self):
        a, b = make_entry("a", 1), make_entry("b", 2)
        self.assertEqual(update_record_entries([a, b], [b], find_agent_processes(a, b)), [b, a])
        # Its agent ended along with every other: the record stays as it was.
        self.assertEqual(update_record_entries([a, b], [], set()), [a, b])

    def test_an_update_where_only_the_time_changed_leaves_the_record_equal(self):
        a = make_entry("a", 1, saved_at=1.0)
        self.assertIs(update_record_entries([a], [make_entry("a", 1, saved_at=50.0)], find_agent_processes(a))[0]["saved_session"],
                      a["saved_session"])
        renamed = make_entry("a", 1, saved_at=50.0, name="renamed")
        self.assertEqual(update_record_entries([a], [renamed], find_agent_processes(a)), [renamed])


class OfferTests(unittest.TestCase):
    def test_offers_the_sessions_whose_agent_and_conversation_no_longer_run_once_each(self):
        entries = [make_entry("a", 1), make_entry("b", 2), make_entry("c", 3), make_entry("a", 4), make_entry("d", 5)]
        still_running = find_agent_processes(entries[1])
        self.assertEqual(list_conversation_ids(choose_record_entries_to_offer(
            entries, lambda process_id, started_at: (process_id, started_at) in still_running, {"c"})), ["a", "d"])

    def test_the_offered_sessions_are_grouped_by_window_in_order(self):
        entries = [make_entry("a", 1, window_id="w1"), make_entry("b", 2, window_id="w2"), make_entry("c", 3, window_id="w1")]
        saved_windows = group_record_entries_into_saved_windows(entries)
        self.assertEqual([(saved_window["terminal_window_id"], list_conversation_ids(
            [{"saved_session": saved_session} for saved_session in saved_window["saved_sessions"]]))
            for saved_window in saved_windows], [("w1", ["a", "c"]), ("w2", ["b"])])
        self.assertEqual(saved_windows[0]["name"], "w1")


if __name__ == "__main__":
    unittest.main()
