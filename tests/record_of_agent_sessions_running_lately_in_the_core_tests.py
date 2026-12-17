"""The core's record of the agent sessions running lately, with a stand-in terminal (no real iTerm2 or
tmux): which sessions it records, the offer to restore those that no longer run once the terminals are
connected and gathered, its updates, and its freeze before macOS restarts."""

import asyncio
import os
import tempfile
import unittest
import unittest.mock

from agent_command_tab import dashboard_core
from agent_command_tab.agent_sessions_running_lately_store import (load_record_of_agent_sessions_running_lately,
                                                                   save_record_of_agent_sessions_running_lately)
from agent_command_tab.dashboard_core import DashboardCore
from agent_sessions_running_lately_store_tests import find_agent_processes, list_conversation_ids, make_entry
from condition_waiting import wait_until_in_a_coroutine
from saved_agent_sessions_in_the_core_tests import make_core


class StandInConnectingTerminalBackend:
    """A terminal that runs and is connected as the test says."""

    def __init__(self, terminal_name, runs=False, is_connected=False):
        self.terminal_name = terminal_name
        self.runs = runs
        self.connected = is_connected

    def is_connected(self):
        return self.connected

    def terminal_runs(self):
        return self.runs


class RecordEntriesOfTheRunningSessionsTests(unittest.TestCase):
    def test_records_each_running_session_whose_conversation_is_found_and_every_agent_process(self):
        # make_core: s1 runs Claude Code in conv-1; s3 runs aider, which can't resume; s4 and s5
        # run Claude Code with no conversation found yet.
        with tempfile.TemporaryDirectory() as folder:
            core, _ = make_core(folder)
            with unittest.mock.patch.object(dashboard_core, "read_start_times_of_the_processes_still_running",
                                            lambda process_ids: {process_id: 1000.0 + process_id for process_id in process_ids}):
                entries, agent_processes = asyncio.run(core.find_record_entries_of_the_agent_sessions_running_now())
        self.assertEqual(list_conversation_ids(entries), ["conv-1"])
        self.assertEqual((entries[0]["agent_process_id"], entries[0]["agent_process_started_at"]), (101, 1101.0))
        self.assertEqual((entries[0]["window"]["terminal_window_id"], entries[0]["window"]["name"]), ("w1", "my-project"))
        self.assertNotIn("saved_sessions", entries[0]["window"])
        self.assertEqual(entries[0]["saved_session"]["terminal_session_id"], "s1")
        self.assertEqual(agent_processes, {(process_id, 1000.0 + process_id) for process_id in (101, 301, 104, 105)})


class WaitForTheTerminalsTests(unittest.TestCase):
    def test_waits_for_every_running_terminal_and_iterm2_then_for_a_gather(self):
        core = DashboardCore(lambda snapshot: None, lambda message: None)
        iterm2, tmux = StandInConnectingTerminalBackend("iTerm2"), StandInConnectingTerminalBackend("tmux", runs=True, is_connected=True)
        core.terminal_backends = [iterm2, tmux]
        core.terminal_backend_by_name = {"iTerm2": iterm2, "tmux": tmux}

        async def check():
            with unittest.mock.patch.object(dashboard_core, "SECONDS_BETWEEN_CHECKS_FOR_THE_TERMINALS_TO_CONNECT", 0.01):
                waiting = asyncio.ensure_future(core.wait_for_a_gather_of_every_terminal_that_runs(must_include_iterm2=True))
                await asyncio.sleep(0.05)
                self.assertFalse(waiting.done())  # tmux is connected, but the record names iTerm2 sessions
                iterm2.runs = True
                await asyncio.sleep(0.05)
                self.assertFalse(waiting.done())  # iTerm2 runs and isn't connected yet
                iterm2.connected = True
                await asyncio.sleep(0.05)
                self.assertFalse(waiting.done())  # no gather since
                self.assertTrue(core.regather_needed.is_set())
                core.gathers_finished += 1
                self.assertTrue(await wait_until_in_a_coroutine(waiting.done, seconds=1))
                # Without iTerm2 sessions in the record, tmux alone will do while iTerm2 doesn't run.
                iterm2.runs = iterm2.connected = False
                waiting = asyncio.ensure_future(core.wait_for_a_gather_of_every_terminal_that_runs(must_include_iterm2=False))
                await asyncio.sleep(0.05)
                core.gathers_finished += 1
                self.assertTrue(await wait_until_in_a_coroutine(waiting.done, seconds=1))
        asyncio.run(check())


class RecordLoopTests(unittest.TestCase):
    def test_offers_the_sessions_that_no_longer_run_then_keeps_the_record_and_freezes_before_a_restart(self):
        old, a, b, c = make_entry("old", 7), make_entry("a", 1), make_entry("b", 2), make_entry("c", 3)
        with tempfile.TemporaryDirectory() as folder:
            file_path = os.path.join(folder, "agent_sessions_running_lately.json")
            save_record_of_agent_sessions_running_lately(file_path, [old, a])
            offers = []
            core = DashboardCore(lambda snapshot: None, lambda message: None, agent_sessions_running_lately_file_path=file_path,
                                 offer_to_restore_agent_sessions=offers.append)
            # Process 50 is an agent the record can't hold (no conversation yet, or a tool that can't resume).
            running = {"entries": [a, b], "agent_processes": find_agent_processes(a, b) | {(50, 150.0)}}
            looks = []

            async def find_record_entries_of_the_agent_sessions_running_now():
                looks.append(1)
                return running["entries"], running["agent_processes"]

            async def wait_for_a_gather_of_every_terminal_that_runs(must_include_iterm2):
                self.assertTrue(must_include_iterm2)  # make_entry's windows are iTerm2's

            async def list_conversation_ids_running_now():
                return {"a"}

            async def wait_for_more_looks(count=3):
                looks_before = len(looks)
                self.assertTrue(await wait_until_in_a_coroutine(lambda: len(looks) >= looks_before + count, seconds=2))

            core.find_record_entries_of_the_agent_sessions_running_now = find_record_entries_of_the_agent_sessions_running_now
            core.wait_for_a_gather_of_every_terminal_that_runs = wait_for_a_gather_of_every_terminal_that_runs
            core.list_conversation_ids_running_now = list_conversation_ids_running_now

            async def check():
                with unittest.mock.patch.object(dashboard_core, "SECONDS_BETWEEN_UPDATES_OF_THE_RECORD_OF_AGENT_SESSIONS_RUNNING_LATELY",
                                                0.01), \
                        unittest.mock.patch.object(dashboard_core, "process_still_runs_since", lambda process_id, started_at: False):
                    task = asyncio.ensure_future(core.keep_the_record_of_agent_sessions_running_lately())
                    try:
                        await wait_for_more_looks()
                        # "a" runs again (an app restart, say); "old" is offered, once.
                        self.assertEqual([[saved_session["conversation_id"] for saved_session in saved_window["saved_sessions"]]
                                          for saved_window in offers[0]], [["old"]])
                        self.assertEqual(len(offers), 1)
                        # The offered session left the record, so it isn't offered again.
                        self.assertEqual(load_record_of_agent_sessions_running_lately(file_path), [a, b])
                        # macOS will restart: iTerm2's agents end one by one, and the record stays,
                        # although an agent it can't hold runs on.
                        core.freeze_the_record_of_agent_sessions_running_lately()
                        running.update(entries=[b], agent_processes=find_agent_processes(b) | {(50, 150.0)})
                        await wait_for_more_looks()
                        self.assertTrue(core.record_of_agent_sessions_running_lately_is_frozen)
                        self.assertEqual(load_record_of_agent_sessions_running_lately(file_path), [a, b])
                        # The restart was called off: an agent that didn't run before the freeze ends it.
                        running.update(entries=[b, c], agent_processes=find_agent_processes(b, c))
                        await wait_for_more_looks()
                        self.assertEqual(load_record_of_agent_sessions_running_lately(file_path), [b, c])
                        self.assertFalse(core.record_of_agent_sessions_running_lately_is_frozen)
                        # Every agent ends at once (iTerm2 quit): the record stays as it was.
                        running.update(entries=[], agent_processes=set())
                        await wait_for_more_looks()
                        self.assertEqual(load_record_of_agent_sessions_running_lately(file_path), [b, c])
                    finally:
                        task.cancel()
            asyncio.run(check())

    def test_the_offered_sessions_leave_the_record_also_while_no_agent_runs(self):
        # After a reboot nothing runs yet, so updates find every recorded session ended, which alone keeps the
        # record; the offer takes them out, so Don't Restore isn't followed by the same offer at the next start.
        old = make_entry("old", 7)
        with tempfile.TemporaryDirectory() as folder:
            file_path = os.path.join(folder, "agent_sessions_running_lately.json")
            save_record_of_agent_sessions_running_lately(file_path, [old])
            offers = []
            core = DashboardCore(lambda snapshot: None, lambda message: None, agent_sessions_running_lately_file_path=file_path,
                                 offer_to_restore_agent_sessions=offers.append)
            looks = []

            async def find_record_entries_of_the_agent_sessions_running_now():
                looks.append(1)
                return [], set()

            async def wait_for_a_gather_of_every_terminal_that_runs(must_include_iterm2):
                pass

            async def list_conversation_ids_running_now():
                return set()

            core.find_record_entries_of_the_agent_sessions_running_now = find_record_entries_of_the_agent_sessions_running_now
            core.wait_for_a_gather_of_every_terminal_that_runs = wait_for_a_gather_of_every_terminal_that_runs
            core.list_conversation_ids_running_now = list_conversation_ids_running_now

            async def check():
                with unittest.mock.patch.object(dashboard_core, "SECONDS_BETWEEN_UPDATES_OF_THE_RECORD_OF_AGENT_SESSIONS_RUNNING_LATELY",
                                                0.01), \
                        unittest.mock.patch.object(dashboard_core, "process_still_runs_since", lambda process_id, started_at: False):
                    task = asyncio.ensure_future(core.keep_the_record_of_agent_sessions_running_lately())
                    try:
                        self.assertTrue(await wait_until_in_a_coroutine(lambda: len(looks) >= 3, seconds=2))
                        self.assertEqual(len(offers), 1)
                        self.assertEqual(load_record_of_agent_sessions_running_lately(file_path), [])
                    finally:
                        task.cancel()
            asyncio.run(check())

    def test_a_failed_look_is_printed_and_the_record_goes_on(self):
        with tempfile.TemporaryDirectory() as folder:
            file_path = os.path.join(folder, "agent_sessions_running_lately.json")
            core = DashboardCore(lambda snapshot: None, lambda message: None, agent_sessions_running_lately_file_path=file_path)
            looks = []
            a = make_entry("a", 1)

            async def find_record_entries_of_the_agent_sessions_running_now():
                looks.append(1)
                if len(looks) == 1:
                    raise OSError("a file that can't be read")
                return [a], find_agent_processes(a)

            async def wait_for_a_gather_of_every_terminal_that_runs(must_include_iterm2):
                pass

            async def list_conversation_ids_running_now():
                raise RuntimeError("the offer fails")

            core.find_record_entries_of_the_agent_sessions_running_now = find_record_entries_of_the_agent_sessions_running_now
            core.wait_for_a_gather_of_every_terminal_that_runs = wait_for_a_gather_of_every_terminal_that_runs
            core.list_conversation_ids_running_now = list_conversation_ids_running_now

            async def check():
                with unittest.mock.patch.object(dashboard_core, "SECONDS_BETWEEN_UPDATES_OF_THE_RECORD_OF_AGENT_SESSIONS_RUNNING_LATELY",
                                                0.01), unittest.mock.patch("sys.stderr"):
                    task = asyncio.ensure_future(core.keep_the_record_of_agent_sessions_running_lately())
                    try:
                        self.assertTrue(await wait_until_in_a_coroutine(lambda: len(looks) >= 3, seconds=2))
                        self.assertFalse(task.done())
                        self.assertEqual(load_record_of_agent_sessions_running_lately(file_path), [a])
                    finally:
                        task.cancel()
            asyncio.run(check())


if __name__ == "__main__":
    unittest.main()
