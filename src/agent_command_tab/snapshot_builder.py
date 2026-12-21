"""Builds the published snapshot from plain data gathered from the terminals.

Everything here is pure: the terminal backends (terminal_backends) gather their windows, tabs and
sessions into plain dicts (the same shape the test fixtures use), and this module turns them
into a ComputerSnapshot.

Shape of a gathered window (see Iterm2TerminalBackend.gather_windows and tmux_terminal_backend.build_gathered_windows):
    {"window_id": str, "terminal_name": "iTerm2" or "tmux",
     "server_started_at": str, or missing (tmux only: when its server started, which a new server's
         reused IDs differ by),
     "frame": (x, y, width, height), or None for a terminal whose windows have no frame of their own (tmux),
     "title": str, "title_override_format": str or None (the title its user gave it),
     "tabs": [{"tab_id": str, "title": str, "title_override_format": str or None,
               "first_session": {"session_id": str, "command_line": str, "job_pid": int or None,
                                 "job_folder": str (the job process's current folder, or ""),
                                 "job_started_at": float or None (when the job process started),
                                 "status_set_in_iterm2": str or None (always None in tmux),
                                 "status_set_in_iterm2_at": float or None (when iTerm2 last reported
                                     changing it, since the dashboard connected),
                                 "status": str or None (the one the row goes by), "path": str,
                                 "is_hidden_behind_a_zoomed_pane": bool (tmux only: another pane of
                                     its window, zoomed to fill it, covers this one)}}]}
"""

import collections
import os

from agent_command_tab.agent_adapters import find_agent_tool_adapter_for_tab
from agent_command_tab.monitor_assignment import assign_windows_to_monitors_by_largest_overlap
from agent_command_tab.open_tool_call_reading import CLAUDE_CODE_QUESTION_TOOL_NAME
from agent_command_tab.session_status_computation import (CLAUDE_AGENTS_STATUSES_TO_STATES, STATES_OF_A_TURN_UNDER_WAY,
                                                          compute_session_status_from_sources,
                                                          map_iterm2_status_value_to_state)
from agent_command_tab.snapshot_data_classes import (AgentSessionEntry, ComputerSnapshot, MonitorEntry,
                                                     WindowEntry, build_tab_identity)

PLACEHOLDER_MONITOR = {"monitor_id": "unknown", "name": "", "frame": (0, 0, 0, 0), "visible_frame": (0, 0, 0, 0)}
# A tool call open this long in the conversation file makes a working agent "running". The file is read every
# 5 seconds, so quick calls (reading or editing a
# file) would otherwise make the state flicker between thinking and running.
SECONDS_BEFORE_AN_OPEN_TOOL_CALL_SHOWS_AS_RUNNING = 5

DisplayedState = collections.namedtuple("DisplayedState", ["state", "since", "status_change_time"])
DisplayedState.__doc__ = ("The state a session's row showed in a snapshot, since when that state had held, and when "
                          "iTerm2's status value had last changed then (compute_displayed_state_since).")


def turns_of_the_agent_run_outside_its_tab(session_reading, agent_process_id):
    """Whether the tab's agent process runs its turns outside the tab (Codex's shared background
    server), as its conversation file last showed: its session reading's
    "process_id_whose_turns_run_outside_the_tab" names that process. Kept with the process rather
    than its conversation, so an ambiguous conversation lookup doesn't clear it, and a new agent
    in the tab doesn't take it over."""
    return bool(agent_process_id) and (session_reading or {}).get("process_id_whose_turns_run_outside_the_tab") == agent_process_id


def session_has_background_work(session_reading):
    """Returns whether processes an agent started keep running in the background, which makes an
    idle session "background": a background task the lights count, or
    a process row in the background (a background shell or a detached job). Helpers such as a
    language server or caffeinate don't count. session_reading is a session's reading, or an
    AgentSessionEntry's _asdict(), which has the same two fields (voice_notifications)."""
    return (session_reading.get("background_task_count", 0) > 0
            or any(child_process.is_background_shell for child_process in session_reading.get("child_processes", ())))


def agent_waits_for_its_first_prompt(session_reading):
    """Returns whether an agent has had no message since it started, which makes its idle session,
    or one without a status yet, "new": its hooks report no prompt since its start, or its tool's
    files show no message in its conversation (agy, whose conversation has no transcript before
    its first message), and its conversation file shows no reply, which a prompt sent while the
    app wasn't running to hear it would have brought."""
    return ((bool(session_reading.get("hooks_report_no_prompt_since_the_agent_started"))
             or bool(session_reading.get("no_message_was_sent_in_its_conversation")))
            and session_reading.get("context_tokens") is None)


def choose_tool_the_agent_is_waiting_on(state, session_reading, now):
    """Returns (name, started at) of the tool a working agent waits on, or None: the command it
    started, found from its processes at once ("running_command"), else the newest tool call of
    any kind (a subagent, a web fetch, an MCP tool) that its conversation file has shown open for
    SECONDS_BEFORE_AN_OPEN_TOOL_CALL_SHOWS_AS_RUNNING or more ("open_tool_call")."""
    if state != "working":
        return None
    if session_reading.get("running_command"):
        return session_reading["running_command"]
    open_tool_call = session_reading.get("open_tool_call") or {}
    open_tool_started_at = open_tool_call.get("open_tool_started_at")
    if open_tool_started_at is not None and now - open_tool_started_at >= SECONDS_BEFORE_AN_OPEN_TOOL_CALL_SHOWS_AS_RUNNING:
        return open_tool_call["open_tool_name"], open_tool_started_at
    return None


# Open tool calls an asking agent's permission prompt is never named for: a call that runs another
# agent (the prompt is then that agent's, for a call of its own, which the main conversation file
# doesn't hold), and a question call (AskUserQuestion) whose question couldn't be read.
TOOLS_A_PERMISSION_PROMPT_IS_NOT_NAMED_FOR = frozenset({"Agent", "Task", CLAUDE_CODE_QUESTION_TOOL_NAME})


def find_what_an_asking_agent_asks(state, session_reading, permission_prompts_are_for_the_open_tool_call):
    """Returns (question text, the tool a permission prompt is for) of an asking agent session, from
    the open tool call its conversation file last showed (open_tool_call_reading): the first question
    of an open AskUserQuestion call, else, for a tool whose permission prompts are for its open call
    (AgentToolAdapter.permission_prompts_are_for_the_open_tool_call), that call's tool, unless it is
    one of TOOLS_A_PERMISSION_PROMPT_IS_NOT_NAMED_FOR. ("", "") when the session isn't asking, or
    the file doesn't tell."""
    if state != "asking":
        return "", ""
    open_tool_call = session_reading.get("open_tool_call") or {}
    question_text = open_tool_call.get("open_tool_question_text") or ""
    if question_text:
        return question_text, ""
    open_tool_name = open_tool_call.get("open_tool_name") or ""
    if permission_prompts_are_for_the_open_tool_call and open_tool_name not in TOOLS_A_PERMISSION_PROMPT_IS_NOT_NAMED_FOR:
        return "", open_tool_name
    return "", ""


def build_tab_identity_of_gathered_tab(gathered_window, gathered_tab):
    """Returns the gathered tab's snapshot_data_classes.build_tab_identity name."""
    return build_tab_identity(gathered_window["terminal_name"], gathered_tab["tab_id"], gathered_window.get("server_started_at"))


def build_folder_display_name(folder_path):
    """Returns the last part of a folder path ("~" for the home folder), or "" for no path."""
    if not folder_path:
        return ""
    normalized_path = os.path.normpath(folder_path)
    if normalized_path == os.path.expanduser("~"):
        return "~"
    return os.path.basename(normalized_path) or normalized_path


def find_title_the_user_gave(gathered_tab_or_window):
    """Returns the title the user gave a gathered tab or window (one whose title_override_format
    is set): its title as shown, else the format itself; None when the user gave it none."""
    if not gathered_tab_or_window.get("title_override_format"):
        return None
    return gathered_tab_or_window.get("title") or gathered_tab_or_window["title_override_format"]


def build_tab_title_without_one_from_the_user(agent_session_name, working_folder, gathered_tab):
    """Returns the title of a tab row whose user gave the tab none: its agent session's name,
    else the last part of its folder (build_folder_display_name), else the terminal's own title
    for the tab, else ""."""
    return agent_session_name or build_folder_display_name(working_folder) or gathered_tab.get("title") or ""


def find_status_set_in_iterm2_since_the_job_started(first_session):
    """Returns the status value iTerm2 was seen to set after the tab's foreground job started, or None.

    Only such a value tells that an unknown program in front reports a status (the generic
    adapter). An older value is left over from the program before: Claude Code's last status can
    stay after it exits, and a `gh` command run at that prompt was listed as an agent. A value iTerm2 already
    held when the dashboard connected has no time, so it doesn't count either. The time is that of
    the status variable's last change, also for a status that only iTerm2's tab bar shows (the
    gather passes that one on while the variable is empty): such a status counts only when the
    variable changed after the job started.
    """
    status_set_at, job_started_at = first_session.get("status_set_in_iterm2_at"), first_session.get("job_started_at")
    if status_set_at is None or job_started_at is None or status_set_at < job_started_at:
        return None
    return first_session.get("status_set_in_iterm2")


def resolve_agent_sessions(gathered_windows, previous_agent_sessions, specific_adapters, generic_adapter,
                           process_is_alive, process_is_stopped):
    """Returns which tabs run an agent, keeping an agent whose tab's foreground job changed while it lives.

    A `commandLine` change alone does not mean the agent exited (Claude Code's
    Ctrl+G opens an editor in the same terminal, and Ctrl+Z suspends the agent). Such a tab keeps
    its agent, marked as in the background, while the process recorded at detection still exists,
    also when the program in front would count as an unknown agent tool (the generic adapter):
    the agent's own hooks can set the status while Ctrl+G's editor is open.

    Args:
        gathered_windows: Gathered window dicts (module docstring).
        previous_agent_sessions: The result of the previous call, or {}.
        specific_adapters: Adapters tried in order.
        generic_adapter: The generic adapter.
        process_is_alive: function(process ID) -> bool.
        process_is_stopped: function(process ID) -> bool (paused, or suspended with Ctrl+Z).

    Returns:
        {session_id: {"adapter": AgentToolAdapter, "process_id": int or None, "is_in_background": bool,
                      "is_stopped": bool, "agent_tool_name": str, "working_folder": the agent
                      process's current folder or "", "started_at": when the agent process started, or None}}.
    """
    agent_sessions = {}
    for gathered_window in gathered_windows:
        for gathered_tab in gathered_window["tabs"]:
            first_session = gathered_tab.get("first_session")
            if not first_session:
                continue
            session_id = first_session["session_id"]
            adapter = find_agent_tool_adapter_for_tab(first_session.get("command_line"),
                                                      find_status_set_in_iterm2_since_the_job_started(first_session),
                                                      specific_adapters, generic_adapter)
            previous_agent_session = previous_agent_sessions.get(session_id)
            previous_agent_lives = (previous_agent_session is not None and previous_agent_session["process_id"]
                                    and process_is_alive(previous_agent_session["process_id"]))
            if (adapter is generic_adapter and previous_agent_lives
                    and previous_agent_session["process_id"] != first_session.get("job_pid")):
                adapter = None  # an unknown program in front of a live agent doesn't replace it, whatever status it has
            if adapter is not None:
                process_id = first_session.get("job_pid")
                agent_sessions[session_id] = {
                    "adapter": adapter, "process_id": process_id, "is_in_background": False,
                    "is_stopped": bool(process_id) and process_is_stopped(process_id),  # until iTerm2 sees the shell in front
                    "agent_tool_name": adapter.name_agent_tool_for_command_line(first_session.get("command_line")),
                    "working_folder": first_session.get("job_folder") or "",
                    "started_at": first_session.get("job_started_at")}
            elif previous_agent_lives:
                agent_sessions[session_id] = dict(previous_agent_session, is_in_background=True,
                                                  is_stopped=process_is_stopped(previous_agent_session["process_id"]))
    return agent_sessions


def compute_context_fill_percent(context_tokens, context_window_tokens):
    """Returns the share of the context window in use as a whole percent (in parentheses in the
    Tokens column), or None while either number is unknown."""
    if not context_tokens or not context_window_tokens:
        return None
    return round(100 * context_tokens / context_window_tokens)


def compute_displayed_state_since(state, raw_status_change_time, previous_displayed_state, now):
    """Returns since when the shown state holds, which the Status sort orders agents in the same
    state by (list_sorting.find_when_the_shown_state_started).

    Args:
        state: The state shown now.
        raw_status_change_time: When iTerm2's status value last changed.
        previous_displayed_state: The DisplayedState from the previous snapshot, or None.
        now: The current time.

    Returns:
        The previous time while the state is unchanged; the status change time when a status
        report newer than the previous snapshot's caused the change; otherwise now (for example
        "done" became "idle" when the tab was seen, also when the status had said idle since
        before then).
    """
    if previous_displayed_state is None:
        return raw_status_change_time
    if previous_displayed_state.state == state:
        return previous_displayed_state.since
    if raw_status_change_time > previous_displayed_state.status_change_time:
        return raw_status_change_time
    return now


def build_agent_session_entry(gathered_tab, agent_session, claude_agent_record, session_tracking,
                              previous_displayed_state, session_reading, seen_session_id, highlighted_session_id, now):
    """Returns the AgentSessionEntry for one agent tab.

    Args:
        gathered_tab: A gathered tab dict (module docstring).
        agent_session: The tab's entry from resolve_agent_sessions, with what the core adds for an
            agent paused from the list (DashboardCore.continue_the_processes_of_agents_no_longer_paused):
            "is_paused_with_the_processes_below_it", and "names_of_processes_its_pause_left_running",
            the names of the processes below the agent that its pause could not stop; and for a
            Claude Code background session the tab shows, which is then the entry's process
            (DashboardCore.follow_the_background_sessions_that_tabs_show), "process_id_that_shows_it",
            the tab's own Claude Code process.
        claude_agent_record: The tab's entry from `claude agents --json` (matched by the agent's
            process ID), or None.
        session_tracking: {"status_change_time": float, "last_time_tab_was_seen": float or None,
            "last_turn_ended_at": float (once a turn ended), "finished_turn_cleared_at": float
            (after a /clear from the list)} for the tab's first session, or None.
        previous_displayed_state: The DisplayedState shown for this session in the previous
            snapshot, or None.
        session_reading: The core's latest session reading for the session, or None (see
            session_status_computation.compute_session_status_from_sources).
        seen_session_id: The session being seen right now, in front in its terminal while that
            terminal is active (dashboard_core.DashboardCore.find_seen_session_id), or None.
        highlighted_session_id: The session shown as in front, or None.
        now: The current time.
    """
    first_session = gathered_tab["first_session"]
    session_id = first_session["session_id"]
    session_tracking = session_tracking or {}
    claude_agent_record = claude_agent_record or {}
    session_reading = session_reading or {}
    # The agent process's folder first; iTerm2's `path` can be empty or stale.
    working_folder = claude_agent_record.get("cwd") or agent_session["working_folder"] or first_session.get("path") or ""
    agent_session_name = claude_agent_record.get("name") or ""
    title_the_user_gave = find_title_the_user_gave(gathered_tab)
    tab_title = title_the_user_gave or build_tab_title_without_one_from_the_user(agent_session_name, working_folder, gathered_tab)
    is_paused_with_the_processes_below_it = agent_session.get("is_paused_with_the_processes_below_it", False)
    names_of_processes_its_pause_left_running = agent_session.get("names_of_processes_its_pause_left_running", ())
    # A finished turn stops waiting to be seen when the tab is seen, or when /clear cleared it.
    last_time_the_finished_turn_was_seen_or_cleared = max(
        (time_ for time_ in (session_tracking.get("last_time_tab_was_seen"), session_tracking.get("finished_turn_cleared_at"))
         if time_ is not None), default=None)
    if agent_session["is_stopped"]:
        # Paused from the list, or suspended with Ctrl+Z by hand, which leaves the processes the
        # agent started in their own process groups running: stopped until it is resumed.
        state = "paused"
        if not is_paused_with_the_processes_below_it:
            reason = "suspended with Ctrl+Z: the agent is stopped, but commands it started may still run"
        elif names_of_processes_its_pause_left_running:
            reason = ("paused: the agent is stopped until it is resumed, but its pause left these processes below it running, "
                      "since they run as another user (with sudo): " + ", ".join(names_of_processes_its_pause_left_running))
        else:
            reason = "paused: the agent and the processes below it are stopped until it is resumed"
        status_since = (previous_displayed_state.since if previous_displayed_state and previous_displayed_state.state == "paused"
                        else now)
    elif agent_session["is_in_background"]:
        # Another program (an editor opened with Ctrl+G) is in front, or a resumed agent is coming
        # back to the front; iTerm2 cleared the status, so the row keeps what it showed before,
        # except "paused", which ended when the agent was resumed.
        state, status_since = (
            (previous_displayed_state.state, previous_displayed_state.since)
            if previous_displayed_state and previous_displayed_state.state != "paused" else ("unknown", now))
        reason = "another program in front of the agent"
    elif (map_iterm2_status_value_to_state(first_session.get("status")) is None
          and claude_agent_record.get("status") in CLAUDE_AGENTS_STATUSES_TO_STATES):
        # iTerm2 has no status for the tab, neither its variable nor its tab bar's (the core reads
        # that when the variable is empty): Claude Code's own report, which the core reads again from
        # its session file for each snapshot. It can't tell "done" from "idle" by itself: a turn end
        # the tracking recorded does, below, and so does the row's last state, when its own report
        # goes from a turn under way to idle. The screen check behind an answered "asking" doesn't run.
        state = CLAUDE_AGENTS_STATUSES_TO_STATES[claude_agent_record["status"]]
        if claude_agent_record["status"] == "shell" and session_reading.get("hooks_report_background_tasks_after_the_turn"):
            state = "idle"  # its turn is over, and its background tasks run
        reason = "from Claude Code's own report of its session: iTerm2 reports no status for this tab"
        if state == "idle" and compute_session_status_from_sources(
                "idle", now, session_tracking.get("last_turn_ended_at"), last_time_the_finished_turn_was_seen_or_cleared,
                session_id == seen_session_id, None)[0] == "done":
            # Its turn's end was recorded while iTerm2 still had a status for the tab, and the tab
            # wasn't seen since: the turn goes on waiting to be seen, as it did under that status.
            state, reason = "done", "turn finished"
        elif state == "idle" and session_id != seen_session_id and previous_displayed_state is not None and (
                previous_displayed_state.state in STATES_OF_A_TURN_UNDER_WAY
                or (previous_displayed_state.state == "done"
                    and (last_time_the_finished_turn_was_seen_or_cleared is None
                         or last_time_the_finished_turn_was_seen_or_cleared < previous_displayed_state.since))):
            # A turn its own report showed under way ended while the tab wasn't seen: it waits to
            # be seen, as "done" does under iTerm2's status, until the tab is seen or its finished
            # turn is cleared with /clear.
            state, reason = "done", "turn finished"
        status_since = compute_displayed_state_since(state, now, previous_displayed_state, now)
    else:
        state, reason = compute_session_status_from_sources(
            first_session.get("status"),
            session_tracking.get("status_change_time", now),
            session_tracking.get("last_turn_ended_at"),
            last_time_the_finished_turn_was_seen_or_cleared,
            session_id == seen_session_id,
            session_reading,
        )
        status_since = compute_displayed_state_since(state, session_tracking.get("status_change_time", now),
                                                     previous_displayed_state, now)
        if state == "error" and session_reading.get("kind_of_api_error_the_last_turn_failed_on"):
            reason = f"the turn ended on an API error ({session_reading['kind_of_api_error_the_last_turn_failed_on']})"
    # An agent with no message yet can't be in a turn, so "new" also stands in for no status at
    # all, as a tool that reports its own state may have none before its first message.
    for session_reading_shows_it, states_it_replaces, state_shown_instead, reason_shown_instead in (
            (agent_waits_for_its_first_prompt, ("idle", "unknown"), "new", "started, with no message sent to it yet"),
            (session_has_background_work, ("idle",), "background", "at its prompt, with background processes running")):
        if state in states_it_replaces and session_reading_shows_it(session_reading):
            state, reason = state_shown_instead, reason_shown_instead
            status_since = compute_displayed_state_since(state, session_tracking.get("status_change_time", now),
                                                         previous_displayed_state, now)
    running_tool = choose_tool_the_agent_is_waiting_on(state, session_reading, now)
    if running_tool is not None and not reason:  # its reason names what running_tool_name names
        reason = f"running {running_tool[0]}"
    question_text, tool_the_permission_prompt_is_for = find_what_an_asking_agent_asks(
        state, session_reading, agent_session["adapter"].permission_prompts_are_for_the_open_tool_call)
    return AgentSessionEntry(
        tab_id=gathered_tab["tab_id"],
        session_id=session_id,
        tab_title=tab_title,
        tab_title_set_by_user=title_the_user_gave is not None,
        agent_session_name=agent_session_name,
        agent_tool_name=agent_session["agent_tool_name"],
        working_folder=working_folder,
        status=state,
        status_reason=reason,
        status_since=status_since,
        is_paused_with_the_processes_below_it=state == "paused" and is_paused_with_the_processes_below_it,
        is_in_front=session_id == highlighted_session_id,
        last_time_tab_was_seen=session_tracking.get("last_time_tab_was_seen"),
        running_tool_name=running_tool[0] if running_tool else "",
        running_tool_started_at=running_tool[1] if running_tool else None,
        context_tokens=session_reading.get("context_tokens"),
        context_fill_percent=compute_context_fill_percent(session_reading.get("context_tokens"),
                                                          session_reading.get("context_window_tokens")),
        memory_bytes=session_reading.get("memory_bytes"),
        cpu_percent=session_reading.get("cpu_percent"),
        started_at=agent_session.get("started_at"),
        slash_commands=agent_session["adapter"].slash_commands,
        background_task_count=session_reading.get("background_task_count", 0),
        child_processes=session_reading.get("child_processes", ()),
        last_message_at=session_reading.get("last_message_at"),
        question_text=question_text,
        tool_the_permission_prompt_is_for=tool_the_permission_prompt_is_for,
    )


def build_exited_agent_session_entry(last_agent_session_entry, ended_at, highlighted_session_id, gathered_tab, session_tracking):
    """Returns the row of an agent that ended without a normal session end (a crash, or
    killed), kept for EXITED_ROW_SECONDS: what its row last showed (name, tool, folder),
    gray and "exited" since it ended, without the readings of a running agent (it keeps when its
    last message was written, which its end doesn't change). A title the user
    gives the tab meanwhile (Rename stays in its menu) is its name, and once the user clears the
    title the tab had when the agent ended, the row is named as a tab without one is. When the
    tab was last seen goes by its tracking, so a look at the tab after its agent ended counts.

    Args:
        last_agent_session_entry: The AgentSessionEntry from the last snapshot before it ended.
        ended_at: When the dashboard noticed its process was gone.
        highlighted_session_id: See build_agent_session_entry.
        gathered_tab: The tab's gathered dict now (module docstring).
        session_tracking: The tab's tracking dict (build_agent_session_entry), which goes on
            after its agent ended, or None: the row then keeps the time it last showed.
    """
    title_the_user_gave = find_title_the_user_gave(gathered_tab)
    if title_the_user_gave is not None:
        last_agent_session_entry = last_agent_session_entry._replace(tab_title=title_the_user_gave, tab_title_set_by_user=True)
    elif last_agent_session_entry.tab_title_set_by_user:
        last_agent_session_entry = last_agent_session_entry._replace(
            tab_title=build_tab_title_without_one_from_the_user(
                last_agent_session_entry.agent_session_name, last_agent_session_entry.working_folder, gathered_tab),
            tab_title_set_by_user=False)
    return last_agent_session_entry._replace(
        status="exited", status_reason="the agent ended without a normal session end (a crash, or killed)",
        status_since=ended_at,
        is_in_front=last_agent_session_entry.session_id == highlighted_session_id,
        last_time_tab_was_seen=(session_tracking or {}).get("last_time_tab_was_seen", last_agent_session_entry.last_time_tab_was_seen),
        running_tool_name="",
        running_tool_started_at=None, context_tokens=None, context_fill_percent=None, memory_bytes=None,
        cpu_percent=None, slash_commands=(), is_paused_with_the_processes_below_it=False, background_task_count=0,
        child_processes=())


def build_window_entry(gathered_window, agent_session_entries):
    """Returns the WindowEntry for a window that has at least one agent session.

    A window without a title of its own is named after its first agent session's folder.
    """
    title_the_user_gave = find_title_the_user_gave(gathered_window)
    return WindowEntry(
        window_id=gathered_window["window_id"],
        title=(title_the_user_gave or build_folder_display_name(agent_session_entries[0].working_folder)
               or gathered_window.get("title") or ""),
        window_title_set_by_user=title_the_user_gave is not None,
        frame=tuple(gathered_window.get("frame") or (0, 0, 0, 0)),
        total_tab_count=len(gathered_window["tabs"]),
        agent_sessions=tuple(agent_session_entries),
        selected_tab_id=gathered_window.get("selected_tab_id"),
        terminal_name=gathered_window["terminal_name"],
        can_move_to_another_monitor=gathered_window.get("frame") is not None,
    )


def build_computer_snapshot(gathered_windows, agent_sessions, monitors, window_order, session_tracking_by_session_id,
                            displayed_state_by_session_id, session_readings_by_session_id, claude_agents_by_process_id, seen_session_id, highlighted_session_id, computer_id,
                            computer_name, now, exited_agent_sessions_by_session_id=None, hooks_status_per_agent_tool=()):
    """Returns the ComputerSnapshot for the gathered terminals' state.

    Args:
        gathered_windows: Gathered window dicts in the terminals' order (module docstring).
        agent_sessions: The tabs that run an agent, from resolve_agent_sessions.
        monitors: Monitor dicts {"monitor_id", "name", "frame", "visible_frame"} from the main
            thread, in NSScreen's order (menu-bar monitor first); empty before the first screen
            layout message. The snapshot lists the monitor groups left to right.
        window_order: Window IDs in the list's order (window_list_ordering).
        session_tracking_by_session_id: Per-session tracking dicts (see build_agent_session_entry).
        displayed_state_by_session_id: {session_id: DisplayedState} from the previous snapshot.
        session_readings_by_session_id: The core's latest session readings (see build_agent_session_entry).
        claude_agents_by_process_id: {process ID: record from `claude agents --json`}.
        seen_session_id: See build_agent_session_entry.
        highlighted_session_id: See build_agent_session_entry.
        computer_id: A stable ID for this computer.
        computer_name: The computer's name.
        now: The current time.
        exited_agent_sessions_by_session_id: {session ID: (the AgentSessionEntry its row last
            showed, when its agent ended)} for the tabs whose agent ended without a normal
            session end, still shown as "exited" (build_exited_agent_session_entry).
        hooks_status_per_agent_tool: ComputerSnapshot.hooks_status_per_agent_tool.

    Returns:
        A ComputerSnapshot. Windows without agent sessions are left out.
    """
    exited_agent_sessions_by_session_id = exited_agent_sessions_by_session_id or {}
    window_entries_by_window_id = {}
    # Numbers the windows of one terminal with the same title, in the terminals' order.
    window_count_by_terminal_and_title = collections.Counter()
    for gathered_window in gathered_windows:
        agent_session_entries = []
        for gathered_tab in gathered_window["tabs"]:
            first_session = gathered_tab.get("first_session")
            agent_session = agent_sessions.get(first_session["session_id"]) if first_session else None
            tab_identity = build_tab_identity_of_gathered_tab(gathered_window, gathered_tab)
            if agent_session is None:
                if first_session and first_session["session_id"] in exited_agent_sessions_by_session_id:
                    agent_session_entries.append(build_exited_agent_session_entry(
                        *exited_agent_sessions_by_session_id[first_session["session_id"]], highlighted_session_id, gathered_tab,
                        session_tracking_by_session_id.get(first_session["session_id"]))._replace(tab_identity=tab_identity))
                continue
            agent_session_entries.append(build_agent_session_entry(
                gathered_tab, agent_session, claude_agents_by_process_id.get(agent_session["process_id"]),
                session_tracking_by_session_id.get(first_session["session_id"]),
                displayed_state_by_session_id.get(first_session["session_id"]),
                session_readings_by_session_id.get(first_session["session_id"]),
                seen_session_id, highlighted_session_id, now)._replace(
                    can_be_paused_while_it_runs=(gathered_window["terminal_name"] != "tmux"
                                                 and not agent_session.get("process_id_that_shows_it")),
                    turns_run_outside_the_tab=turns_of_the_agent_run_outside_its_tab(
                        session_readings_by_session_id.get(first_session["session_id"]), agent_session["process_id"]),
                    tab_identity=tab_identity))
        if agent_session_entries:
            window_entry = build_window_entry(gathered_window, agent_session_entries)
            terminal_and_title = (window_entry.terminal_name, window_entry.title)
            window_count_by_terminal_and_title[terminal_and_title] += 1
            window_entries_by_window_id[gathered_window["window_id"]] = window_entry._replace(
                number_among_windows_with_the_same_title=window_count_by_terminal_and_title[terminal_and_title])

    monitors_left_to_right = sorted(monitors, key=lambda monitor: (monitor["frame"][0], monitor["frame"][1])) or [PLACEHOLDER_MONITOR]
    # A window without a frame of its own (a tmux session) goes with the menu-bar monitor.
    menu_bar_monitor_index = monitors_left_to_right.index(monitors[0]) if monitors else 0
    monitor_index_by_window_id = assign_windows_to_monitors_by_largest_overlap(
        {window_id: window_entry.frame for window_id, window_entry in window_entries_by_window_id.items()
         if window_entry.can_move_to_another_monitor},
        [monitor["frame"] for monitor in monitors_left_to_right])
    ordered_window_ids = [window_id for window_id in window_order if window_id in window_entries_by_window_id]
    window_ids_in_the_order = set(window_order)
    ordered_window_ids += [window_id for window_id in window_entries_by_window_id if window_id not in window_ids_in_the_order]
    monitor_entries = []
    for monitor_index, monitor in enumerate(monitors_left_to_right):
        monitor_entries.append(MonitorEntry(
            monitor_id=monitor["monitor_id"],
            name=monitor["name"],
            frame=tuple(monitor["frame"]),
            visible_frame=tuple(monitor["visible_frame"]),
            windows=tuple(window_entries_by_window_id[window_id] for window_id in ordered_window_ids
                          if monitor_index_by_window_id.get(window_id, menu_bar_monitor_index) == monitor_index),
        ))
    return ComputerSnapshot(computer_id=computer_id, computer_name=computer_name, taken_at=now,
                            monitors=tuple(monitor_entries), hooks_status_per_agent_tool=tuple(hooks_status_per_agent_tool),
                            open_tab_identities=tuple(build_tab_identity_of_gathered_tab(gathered_window, gathered_tab)
                                                      for gathered_window in gathered_windows
                                                      for gathered_tab in gathered_window["tabs"]))
