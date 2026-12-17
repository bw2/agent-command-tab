"""The record of the agent sessions running lately, which the core keeps on its own (without the user
saving anything), so that after the Mac restarted, or iTerm2 quit or crashed, the app can offer to
resume the conversations that ran then. It is kept in a file next to the settings, apart from the
saved sessions (saved_agent_sessions_store), whose format its entries reuse so a restore takes them as
it takes saved ones. Pure functions apart from the file reading and writing.

The file holds a list of entries, one per agent session:
    {"window": its terminal window, as a saved window without its "saved_sessions",
     "saved_session": the saved session that resumes it,
     "agent_process_id": its agent's process ID, "agent_process_started_at": when that process started,
         which tells it from a later process given the same ID}

The record lists the agent sessions that ran at its last update, except that an update finding every
one of a terminal's ended at once leaves those as they were (update_record_entries): quitting iTerm2 ends all of its
agents a moment before it ends the app's connection, and the record kept then is the one to offer. A
Mac that crashes or loses power ends nothing first, and neither does iTerm2 crashing, which leaves no
way to see its agents end. Before a restart, shutdown or logout macOS tells the app, and the core
then stops updating the record (DashboardCore.freeze_the_record_of_agent_sessions_running_lately).
"""

import os

from agent_command_tab.saved_agent_sessions_store import build_saved_window_from_stored_value, find_saved_window_key
from agent_command_tab.settings_store import SETTINGS_FOLDER, is_number, read_json_file, write_json_file_atomically

AGENT_SESSIONS_RUNNING_LATELY_FILE_PATH = os.path.join(SETTINGS_FOLDER, "agent_sessions_running_lately.json")


def build_record_entry(saved_window, saved_session, agent_process_id, agent_process_started_at):
    """Returns the entry of a running agent session, from the saved window of its terminal window
    (its "saved_sessions" left out) and its saved session."""
    return {"window": {field_name: value for field_name, value in saved_window.items() if field_name != "saved_sessions"},
            "saved_session": saved_session, "agent_process_id": agent_process_id,
            "agent_process_started_at": agent_process_started_at}


def build_record_entry_from_stored_value(value):
    """Returns the entry a stored value describes, or None when it doesn't have that shape."""
    if not (isinstance(value, dict) and isinstance(value.get("window"), dict)
            and isinstance(value.get("agent_process_id"), int) and is_number(value.get("agent_process_started_at"))):
        return None
    saved_window = build_saved_window_from_stored_value(dict(value["window"], saved_sessions=[value.get("saved_session")]))
    if saved_window is None:
        return None
    return build_record_entry(saved_window, saved_window["saved_sessions"][0], value["agent_process_id"],
                              value["agent_process_started_at"])


def load_record_of_agent_sessions_running_lately(file_path):
    """Returns the file's entries; [] when it is missing or unreadable, and without entries that
    don't have the right shape."""
    stored_entries = read_json_file(file_path, list)
    if stored_entries is None:
        return []
    return [entry for entry in map(build_record_entry_from_stored_value, stored_entries) if entry is not None]


def save_record_of_agent_sessions_running_lately(file_path, entries):
    write_json_file_atomically(entries, file_path)


def find_agent_process_of_entry(entry):
    """Returns (agent process ID, when it started), which names the agent process of an entry."""
    return entry["agent_process_id"], entry["agent_process_started_at"]


def update_record_entries(entries, entries_running_now, agent_processes_running_now):
    """Returns the record's entries after a look at the agent sessions that run now, each terminal's
    on its own (update_record_entries_of_one_terminal): a tmux agent that runs on while iTerm2
    quits doesn't keep iTerm2's from staying. The terminals' entries follow one another in the
    order each terminal is first named.

    Args:
        entries: The record's entries before.
        entries_running_now: An entry for each agent session that runs now and whose conversation
            was found, in the list's order.
        agent_processes_running_now: (process ID, start time) of every agent process that runs now,
            also of those whose conversation wasn't found this time (a lookup that failed for now),
            whose entry from before is kept.
    """
    terminal_names = list(dict.fromkeys(entry["window"]["terminal_name"] for entry in [*entries, *entries_running_now]))
    return [updated_entry for terminal_name in terminal_names for updated_entry in update_record_entries_of_one_terminal(
        [entry for entry in entries if entry["window"]["terminal_name"] == terminal_name],
        [entry for entry in entries_running_now if entry["window"]["terminal_name"] == terminal_name],
        agent_processes_running_now)]


def update_record_entries_of_one_terminal(entries, entries_running_now, agent_processes_running_now):
    """Returns one terminal's record entries after a look at its agent sessions that run now
    (update_record_entries's arguments, for that terminal's entries).

    Returns:
        The entries before, unchanged, when every one of their agents has ended and no agent runs
        now whose conversation was found (iTerm2 quitting ends them all at once). Otherwise the
        entries running now, then those from before whose agent still runs but has no new entry.
        An entry running now whose saved session is the same as before apart from when it was saved
        keeps the one from before, so a record in which nothing changed stays equal to the one before.
    """
    if (entries and not entries_running_now
            and not any(find_agent_process_of_entry(entry) in agent_processes_running_now for entry in entries)):
        return entries
    saved_session_before_by_agent_process = {find_agent_process_of_entry(entry): entry["saved_session"] for entry in entries}

    def keep_the_saved_session_from_before_when_only_its_time_changed(entry):
        saved_session_before = saved_session_before_by_agent_process.get(find_agent_process_of_entry(entry))
        if saved_session_before is not None and dict(saved_session_before, saved_at=None) == dict(entry["saved_session"], saved_at=None):
            return dict(entry, saved_session=saved_session_before)
        return entry
    entries_running_now = list(map(keep_the_saved_session_from_before_when_only_its_time_changed, entries_running_now))
    agent_processes_with_a_new_entry = {find_agent_process_of_entry(entry) for entry in entries_running_now}
    return [*entries_running_now, *(entry for entry in entries
                                    if find_agent_process_of_entry(entry) in agent_processes_running_now
                                    and find_agent_process_of_entry(entry) not in agent_processes_with_a_new_entry)]


def choose_record_entries_to_offer(entries, agent_process_still_runs, conversation_ids_running_now):
    """Returns the record's entries whose conversations the app offers to resume: those whose agent
    process no longer runs and whose conversation doesn't run now; one entry per conversation, the first.

    Args:
        entries: The record's entries.
        agent_process_still_runs: Called with (process ID, start time); whether that process still runs.
        conversation_ids_running_now: The conversations agents run now (DashboardCore.list_conversation_ids_running_now).
    """
    entries_to_offer = []
    conversation_ids_offered = set()
    for entry in entries:
        conversation_id = entry["saved_session"]["conversation_id"]
        if (conversation_id not in conversation_ids_running_now and conversation_id not in conversation_ids_offered
                and not agent_process_still_runs(*find_agent_process_of_entry(entry))):
            entries_to_offer.append(entry)
            conversation_ids_offered.add(conversation_id)
    return entries_to_offer


def group_record_entries_into_saved_windows(entries):
    """Returns the entries as saved windows (saved_agent_sessions_store's format), which a restore
    takes: one per terminal window, in the order each window is first named, each with its entries'
    saved sessions in their order and the window's details from its first entry."""
    saved_window_by_window_key = {}
    for entry in entries:
        window_key = find_saved_window_key(entry["window"])
        if window_key not in saved_window_by_window_key:
            saved_window_by_window_key[window_key] = dict(entry["window"], saved_sessions=[])
        saved_window_by_window_key[window_key]["saved_sessions"].append(entry["saved_session"])
    return list(saved_window_by_window_key.values())
