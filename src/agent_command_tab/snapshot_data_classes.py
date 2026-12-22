"""The snapshot that the core publishes to every view.

Plain, immutable records that convert to JSON, so that a later web page, phone app or second
computer can receive exactly what the menu bar list receives. They are named tuples (not data
classes, which would need type annotations), so equal contents compare equal, which the views
use to redraw only the rows that changed. Frames are (x, y, width, height) tuples in points,
with the origin at the bottom-left of the main monitor.
"""

import collections

# Each optional field beside its default, so a field added or moved can't take another's default.
AGENT_SESSION_ENTRY_DEFAULTS_BY_OPTIONAL_FIELD = {
    "status_reason": "", "status_since": 0.0, "context_fill_percent": None,
    "background_task_count": 0, "is_in_front": False, "last_time_tab_was_seen": None,
    "running_tool_name": "", "running_tool_started_at": None, "context_tokens": None, "started_at": None,
    "memory_bytes": None, "cpu_percent": None, "slash_commands": (), "is_paused_with_the_processes_below_it": False,
    "child_processes": (), "can_be_paused_while_it_runs": True, "turns_run_outside_the_tab": False,
    "last_message_at": None, "question_text": "", "tool_the_permission_prompt_is_for": "", "tab_identity": "",
    "turn_only_took_note_of_a_background_task": False,
}
AgentSessionEntry = collections.namedtuple(
    "AgentSessionEntry",
    ["tab_id", "session_id", "tab_title", "tab_title_set_by_user", "agent_session_name", "agent_tool_name",
     "working_folder", "status"] + list(AGENT_SESSION_ENTRY_DEFAULTS_BY_OPTIONAL_FIELD),
    defaults=list(AGENT_SESSION_ENTRY_DEFAULTS_BY_OPTIONAL_FIELD.values()),
)
AgentSessionEntry.__doc__ = ("One terminal tab (an iTerm2 tab, or a tmux window) whose first pane runs an agent "
                             "session. last_time_tab_was_seen is when the tab was last seen in front in its terminal "
                             "(dashboard_core.DashboardCore.find_seen_session_id), or None. "
                             "running_tool_name is the tool a working agent waits on, and running_tool_started_at "
                             "when it started (snapshot_builder.choose_tool_the_agent_is_waiting_on): a "
                             "command it started in this turn (for example \"python3\"), or another tool open for "
                             "5 seconds or more (for example \"Agent\"), or \"\" while it thinks. context_tokens is how many "
                             "tokens its context holds, from its conversation file, or None if unknown, and "
                             "context_fill_percent that as a whole percent of its context window, or None. "
                             "started_at is when the agent's process started (the Created Time column), or None. "
                             "memory_bytes and cpu_percent are what the agent process and all the processes below it "
                             "use (physical memory to the megabyte; percent of one CPU core, a whole number), or "
                             "None until they are read. slash_commands are the commands the tab's menu can type "
                             "into its agent tool (its adapter's), in menu order. is_paused_with_the_processes_below_it "
                             "is True for a paused row whose pause also stopped the processes below the agent (Pause "
                             "from the list; its status_reason names any of them the pause could not stop, which "
                             "run as another user), False for an agent suspended with Ctrl+Z by hand. "
                             "can_be_paused_while_it_runs is False in tmux, which would undo a pause "
                             "(agent_session_pausing); a Ctrl+Z there can still be followed by a pause. It is "
                             "False too for a Claude Code background session the tab shows, whose process Claude "
                             "Code's daemon runs (DashboardCore.follow_the_background_sessions_that_tabs_show). "
                             "turns_run_outside_the_tab is True for a Codex session whose turns run in Codex's shared "
                             "background server, which is never paused, also after a Ctrl+Z. A row whose agent "
                             "ended without a normal session end (a crash, or killed) has the status "
                             "\"exited\", its status_since when that was noticed. background_task_count is "
                             "how many background shells and background agents it runs, and "
                             "child_processes the ChildProcessEntry of each process it started, oldest first. "
                             "last_message_at is when the last message of its conversation was written, by its "
                             "conversation file (last_message_time_reading), or None when that isn't known; the "
                             "Last Msg column counts from it (find_last_message_time_unless_the_agent_is_working). "
                             "While the session is \"asking\", question_text is the first question it asks (Claude "
                             "Code's AskUserQuestion tool), and tool_the_permission_prompt_is_for the tool it asks "
                             "permission to use (\"Bash\"), each \"\" when unknown or for another kind of asking "
                             "(snapshot_builder.find_what_an_asking_agent_asks); a voice notification reads them out. "
                             "tab_identity names the tab for good (build_tab_identity), for a setting kept for it. "
                             "turn_only_took_note_of_a_background_task is True while the current or last turn is one "
                             "that a background task's notification started (a Claude Code task that ended) and in "
                             "which the agent called no tool, by its conversation file "
                             "(context_window_usage.read_whether_the_turn_only_took_note_of_a_background_task_from_claude_code_transcript); "
                             "its end isn't announced (voice_notifications.announcement_still_holds).")

ChildProcessEntry = collections.namedtuple(
    "ChildProcessEntry", ["process_id", "command_text", "started_at", "is_background_shell", "memory_bytes", "cpu_percent"])
ChildProcessEntry.__doc__ = ("One process an agent started, a sub row of its open tab row: "
                             "the command it runs (agent_process_tree.list_child_processes_of_the_agent), when that "
                             "command started, whether it is a command left running in the background, and what it and the "
                             "processes below it use (None while memory and CPU use aren't read).")

WindowEntry = collections.namedtuple(
    "WindowEntry",
    ["window_id", "title", "window_title_set_by_user", "frame", "total_tab_count", "agent_sessions", "selected_tab_id",
     "number_among_windows_with_the_same_title", "terminal_name", "can_move_to_another_monitor"],
    defaults=[None, 1, "iTerm2", True],
)
WindowEntry.__doc__ = ("One terminal window with at least one agent session tab: an iTerm2 window, or a tmux "
                       "session (whose tabs are its tmux windows). total_tab_count includes the tabs "
                       "that are hidden because they run no agent. selected_tab_id is the window's own selected "
                       "tab, which may run no agent (unlike is_in_front, which marks only the key window's tab). "
                       "number_among_windows_with_the_same_title is 1 for the first window of its terminal with its "
                       "title (in the terminals' order), 2 for the next one of that terminal, and so on "
                       "(build_window_title_shown_in_the_list). "
                       "terminal_name is the terminal it belongs to (\"iTerm2\", \"tmux\"); a tab moves only "
                       "between windows of the same terminal. can_move_to_another_monitor is False for a window "
                       "without a frame of its own (a tmux session), listed with the menu-bar monitor.")

MonitorEntry = collections.namedtuple("MonitorEntry", ["monitor_id", "name", "frame", "visible_frame", "windows"])
MonitorEntry.__doc__ = "One monitor and the windows assigned to it, in the core's window list order."

ComputerSnapshot = collections.namedtuple(
    "ComputerSnapshot", ["computer_id", "computer_name", "taken_at", "monitors", "hooks_status_per_agent_tool",
                         "conversation_search_text_revision", "open_tab_identities", "terminal_names_whose_open_tabs_are_known"],
    defaults=[(), 0, (), ()],
)
ComputerSnapshot.__doc__ = ("Everything one computer's core knows, at one moment. hooks_status_per_agent_tool holds "
                            "(agent tool name, hooks_installer.check_hooks's status) pairs, one for each tool the "
                            "app has hooks for. conversation_search_text_revision counts the changes of the "
                            "conversation text the list's search looks through, which the snapshot doesn't hold "
                            "itself: a new count tells a list with a search to ask the core again. "
                            "open_tab_identities are the tab_identity of every tab the terminals listed, those that "
                            "run no agent too, so a setting kept for a tab is forgotten once the tab closes, and not "
                            "while its agent is gone for a moment; they are complete only for the terminals in "
                            "terminal_names_whose_open_tabs_are_known: those the last gather read, and those that "
                            "don't run (DashboardCore.terminal_names_whose_open_tabs_are_known).")


def build_tab_identity(terminal_name, tab_id, server_started_at=None):
    """Returns a name for a tab that no later tab gets: its terminal's name and its ID, and, in a
    terminal whose new server gives its IDs out again (tmux), when that server started
    ("tmux:@3:1797878943"; "iTerm2:12")."""
    return ":".join([terminal_name, tab_id] + ([str(server_started_at)] if server_started_at is not None else []))


def find_terminal_name_of_tab_identity(tab_identity):
    """Returns the terminal a build_tab_identity name names a tab of."""
    return tab_identity.split(":", 1)[0]


def convert_snapshot_to_json_ready_dict(snapshot):
    """Returns the snapshot as nested dicts and lists that json.dumps accepts.

    Args:
        snapshot: A ComputerSnapshot, or any of the records above.

    Returns:
        A dict (for a record), a list (for a tuple of records), or the value itself.
    """
    if hasattr(snapshot, "_asdict"):
        return {field_name: convert_snapshot_to_json_ready_dict(value) for field_name, value in snapshot._asdict().items()}
    if isinstance(snapshot, (tuple, list)):
        return [convert_snapshot_to_json_ready_dict(value) for value in snapshot]
    return snapshot


def rename_window_entry(window_entry, new_title):
    """Returns the window entry with a new title, for a rename the list shows before a snapshot
    from the core confirms it: numbered 1 until that snapshot numbers it among the windows with
    the new title, rather than keeping the old title's number."""
    return window_entry._replace(title=new_title, number_among_windows_with_the_same_title=1)


def replace_title_in_snapshot(snapshot, kind, item_id, new_title):
    """Returns the snapshot with one window's title (kind "window") or one tab's title (kind
    "tab") replaced, for a rename the list shows before a snapshot from the core confirms it."""

    def replace_title_in_window(window_entry):
        if kind == "window":
            return rename_window_entry(window_entry, new_title) if window_entry.window_id == item_id else window_entry
        return window_entry._replace(agent_sessions=tuple(
            entry._replace(tab_title=new_title) if entry.tab_id == item_id else entry for entry in window_entry.agent_sessions))
    return snapshot._replace(monitors=tuple(
        monitor_entry._replace(windows=tuple(replace_title_in_window(window_entry) for window_entry in monitor_entry.windows))
        for monitor_entry in snapshot.monitors))


def build_window_title_shown_in_the_list(window_entry):
    """Returns the window's title, with its number after it for the second and later windows
    with that title ("tandem-repeat-catalogs (2)"): a window opened in the same folder as
    another otherwise looks like the same window. A window of a
    terminal other than iTerm2 has its terminal's name before it ("tmux: research"), so a tmux
    session can't be taken for an iTerm2 window."""
    number = window_entry.number_among_windows_with_the_same_title
    title = window_entry.title if number == 1 else f"{window_entry.title} ({number})"
    return title if window_entry.terminal_name == "iTerm2" else f"{window_entry.terminal_name}: {title}"


def find_last_message_time_unless_the_agent_is_working(agent_session_entry):
    """Returns when the last message of the agent session's conversation was written, for the
    Last Msg column and the sort order of that name, which both go by this one rule: None while
    the agent is working, since its next message is on its way, and None when the time isn't
    known."""
    return None if agent_session_entry.status == "working" else agent_session_entry.last_message_at


def iterate_agent_session_entries(snapshot):
    """Yields (monitor_entry, window_entry, agent_session_entry) for every agent session.

    Args:
        snapshot: A ComputerSnapshot.
    """
    for monitor_entry in snapshot.monitors:
        for window_entry in monitor_entry.windows:
            for agent_session_entry in window_entry.agent_sessions:
                yield monitor_entry, window_entry, agent_session_entry


SECONDS_A_TAB_COUNTS_AS_RECENTLY_USED = 24 * 60 * 60


def choose_folder_for_new_agent_window(snapshot, now, home_folder):
    """Returns the folder a new window's agent session starts in: the
    folder of the tab in front, else of the tab seen most recently within the last 24 hours,
    else the home folder.

    Args:
        snapshot: The latest ComputerSnapshot, or None before the first one.
        now: The current time.
        home_folder: The user's home folder.
    """
    agent_session_entries = [entry for _, _, entry in iterate_agent_session_entries(snapshot) if entry.working_folder] \
        if snapshot else []
    front_entry = next((entry for entry in agent_session_entries if entry.is_in_front), None)
    if front_entry is not None:
        return front_entry.working_folder
    recently_seen_entries = [entry for entry in agent_session_entries if entry.last_time_tab_was_seen is not None
                             and now - entry.last_time_tab_was_seen <= SECONDS_A_TAB_COUNTS_AS_RECENTLY_USED]
    if recently_seen_entries:
        return max(recently_seen_entries, key=lambda entry: entry.last_time_tab_was_seen).working_folder
    return home_folder
