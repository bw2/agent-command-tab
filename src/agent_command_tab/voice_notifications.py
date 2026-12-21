"""Voice notifications: an agent session that asks a question, or that finished its turn and every
background process it ran, says so out loud, unless its tab is the one in front: in the Kokoro voice
the settings choose (kokoro_speech), or with macOS's `say` command, in the voice chosen in System
Settings > Accessibility > Spoken Content, when they choose that or until Kokoro's files are downloaded.

Which sessions speak follows the voice_notifications setting (settings_store.VOICE_NOTIFICATIONS_CHOICES):
none, those whose tabs are in tab_identities_with_voice_notifications, or all. A state change is
announced only once it has held for SECONDS_A_STATE_HOLDS_BEFORE_IT_IS_ANNOUNCED, so a permission
prompt a hook answers at once, or a turn that ends and goes on right away, says nothing.

Pure functions, apart from VoiceAnnouncementSpeaker, which runs the speaking commands.
"""

import collections
import itertools
import os
import queue
import subprocess
import threading

from agent_command_tab.kokoro_speech import build_kokoro_helper_command
from agent_command_tab.settings_store import MACOS_SYSTEM_VOICE_CHOICE
from agent_command_tab.snapshot_builder import session_has_background_work
from agent_command_tab.snapshot_data_classes import find_terminal_name_of_tab_identity, iterate_agent_session_entries

SECONDS_A_STATE_HOLDS_BEFORE_IT_IS_ANNOUNCED = 3
# The states of a session in the middle of its work. "background" is idle with background
# processes still running; a "done" session (its turn ended while its tab wasn't in front:
# session_status_computation.compute_session_status_from_sources) may have some running too.
STATES_OF_A_SESSION_AT_WORK = frozenset({"working", "asking", "background"})
SAY_COMMAND_PATH = "/usr/bin/say"
# A speaking command that runs longer than this for each text it speaks is stopped (a stuck audio device).
SECONDS_A_SPEAKING_COMMAND_MAY_RUN_PER_TEXT = 60
# A longer question is cut at a space before this many characters, so one announcement doesn't go on for a minute.
LONGEST_SPOKEN_QUESTION_LENGTH = 300
# An MCP server's tool is named "mcp__<server>__<tool>"; only the tool's part is spoken.
MCP_TOOL_NAME_PREFIX = "mcp__"

PendingVoiceAnnouncement = collections.namedtuple("PendingVoiceAnnouncement", ["tab_identity", "kind", "noticed_at", "due_at"])
PendingVoiceAnnouncement.__doc__ = ("A state change of the agent session in a tab (its AgentSessionEntry.tab_identity), noticed "
                                    "at noticed_at, to announce once it has held until due_at: kind is \"question\" or "
                                    "\"finished\" (find_kind_of_state_change_to_announce).")


def session_has_voice_notifications(settings, tab_identity):
    """Returns whether the agent session in the tab (AgentSessionEntry.tab_identity) speaks its
    voice notifications, by the voice_notifications setting and, for "selected_sessions",
    tab_identities_with_voice_notifications."""
    if settings["voice_notifications"] == "all_sessions":
        return True
    return (settings["voice_notifications"] == "selected_sessions"
            and tab_identity in settings["tab_identities_with_voice_notifications"])


def list_tab_identities_of_listed_agent_sessions(snapshot):
    """Returns the tab identities of the snapshot's agent sessions, in list order."""
    return [entry.tab_identity for _, _, entry in iterate_agent_session_entries(snapshot)]


def bring_tab_identities_with_voice_notifications_up_to_date(settings, snapshot):
    """Returns the settings with every listed agent session's tab added to
    tab_identities_with_voice_notifications while voice_notifications is "all_sessions" (so a later
    switch to "selected_sessions" keeps them all on, and a new session starts with them on), and
    the tabs that closed taken out: those of a terminal whose open tabs the snapshot knows all of
    (terminal_names_whose_open_tabs_are_known) that aren't among its open_tab_identities.

    Args:
        settings: The app's settings; not changed.
        snapshot: The latest ComputerSnapshot, or None before the first one.

    Returns:
        settings itself when nothing changed, else a new dict.
    """
    if snapshot is None:
        return settings
    tab_identities = list(settings["tab_identities_with_voice_notifications"])
    if settings["voice_notifications"] == "all_sessions":
        tab_identities += [tab_identity for tab_identity in list_tab_identities_of_listed_agent_sessions(snapshot)
                           if tab_identity not in tab_identities]
    open_tab_identities = set(snapshot.open_tab_identities)
    tab_identities = [tab_identity for tab_identity in tab_identities if tab_identity in open_tab_identities
                      or find_terminal_name_of_tab_identity(tab_identity) not in snapshot.terminal_names_whose_open_tabs_are_known]
    if tab_identities == settings["tab_identities_with_voice_notifications"]:
        return settings
    return dict(settings, tab_identities_with_voice_notifications=tab_identities)


def menu_item_turns_voice_notifications_on(settings, tab_identities):
    """Returns whether the menu item for these tabs is "Enable voice notifications" (True: one of
    them has them off) rather than "Disable voice notifications" (False: all have them on)."""
    return not all(session_has_voice_notifications(settings, tab_identity) for tab_identity in tab_identities)


def change_voice_notifications_of_tabs(settings, tab_identities, turn_on, snapshot):
    """Returns the settings with voice notifications turned on or off for the agent sessions in
    these tabs, from a row's menu or its speaker icon. That works whatever the voice_notifications
    setting is: it becomes "selected_sessions". From "off", only these tabs then have them on (the
    ones on before then are forgotten); from "all_sessions", every listed tab but these.

    Args:
        settings: The app's settings; not changed.
        tab_identities: The tabs to change (AgentSessionEntry.tab_identity).
        turn_on: True to turn them on, False to turn them off.
        snapshot: The latest ComputerSnapshot, or None, for the tabs "all_sessions" had on.

    Returns:
        settings itself when nothing changes (turning on from "all_sessions", or off from "off"), else a new dict.
    """
    choice = settings["voice_notifications"]
    if (choice, turn_on) in (("all_sessions", True), ("off", False)):
        return settings
    if choice == "off":
        tab_identities_turned_on = []
    else:
        tab_identities_turned_on = list(settings["tab_identities_with_voice_notifications"])
        if choice == "all_sessions" and snapshot is not None:
            tab_identities_turned_on += [tab_identity for tab_identity in list_tab_identities_of_listed_agent_sessions(snapshot)
                                         if tab_identity not in tab_identities_turned_on]
    if turn_on:
        tab_identities_turned_on += [tab_identity for tab_identity in tab_identities if tab_identity not in tab_identities_turned_on]
    else:
        tab_identities_turned_on = [tab_identity for tab_identity in tab_identities_turned_on if tab_identity not in tab_identities]
    return dict(settings, voice_notifications="selected_sessions", tab_identities_with_voice_notifications=tab_identities_turned_on)


def agent_session_is_at_work(agent_session_entry):
    """Returns whether the agent session is in the middle of its work (STATES_OF_A_SESSION_AT_WORK),
    or "done" with background processes still running."""
    return (agent_session_entry.status in STATES_OF_A_SESSION_AT_WORK
            or (agent_session_entry.status == "done" and session_has_background_work(agent_session_entry._asdict())))


def find_kind_of_state_change_to_announce(previous_entry, entry):
    """Returns "question" for an agent session that started asking, "finished" for one that was
    at its work (agent_session_is_at_work) and now has finished all of it, with no process it
    started running in the background any more, or None for any other change. A finish is "done"
    (its turn ended while its tab wasn't in front), or "idle" after "background": the last
    background process of a turn already seen ended.

    Args:
        previous_entry: The session's AgentSessionEntry in the previous snapshot.
        entry: Its AgentSessionEntry in the new one.
    """
    if entry.status == "asking" and previous_entry.status != "asking":
        return "question"
    if session_has_background_work(entry._asdict()):
        return None
    if (entry.status == "done" and agent_session_is_at_work(previous_entry)) or (
            entry.status == "idle" and previous_entry.status == "background"):
        return "finished"
    return None


def announcement_still_holds(announcement, agent_session_entry):
    """Returns whether what a pending announcement says is still true of the agent session: it
    still asks ("question"), or it is still at its prompt with no background work, and its tab
    wasn't seen since the finish was noticed ("finished"; a "done" session that is seen becomes "idle")."""
    if announcement.kind == "question":
        return agent_session_entry.status == "asking"
    return (agent_session_entry.status in ("done", "idle") and not session_has_background_work(agent_session_entry._asdict())
            and (agent_session_entry.last_time_tab_was_seen is None
                 or agent_session_entry.last_time_tab_was_seen < announcement.noticed_at))


def build_agent_session_entries_by_tab_identity(snapshot):
    """Returns {tab identity: AgentSessionEntry} of the snapshot's agent sessions ({} for None)."""
    return {entry.tab_identity: entry for _, _, entry in iterate_agent_session_entries(snapshot)} if snapshot is not None else {}


def add_announcements_of_state_changes(pending_announcements, previous_entries_by_tab_identity, snapshot, now):
    """Returns the pending announcements with one added for each agent session whose state change
    since the previous snapshot is announced (find_kind_of_state_change_to_announce), due
    SECONDS_A_STATE_HOLDS_BEFORE_IT_IS_ANNOUNCED from now, unless its tab is in front. A session not
    in the previous snapshot (also every session of the first one) has no change to announce. A
    new announcement of a tab's question or finish takes the place of one still pending, so a
    state that comes back during the wait is announced once.

    Args:
        pending_announcements: PendingVoiceAnnouncement list; not changed.
        previous_entries_by_tab_identity: build_agent_session_entries_by_tab_identity of the previous snapshot.
        snapshot: The new ComputerSnapshot.
        now: The current time.
    """
    pending_announcements = list(pending_announcements)
    for tab_identity, entry in build_agent_session_entries_by_tab_identity(snapshot).items():
        previous_entry = previous_entries_by_tab_identity.get(tab_identity)
        kind = find_kind_of_state_change_to_announce(previous_entry, entry) if previous_entry else None
        if kind is None or entry.is_in_front:
            continue
        pending_announcements = [announcement for announcement in pending_announcements
                                 if (announcement.tab_identity, announcement.kind) != (tab_identity, kind)]
        pending_announcements.append(PendingVoiceAnnouncement(tab_identity, kind, now, now + SECONDS_A_STATE_HOLDS_BEFORE_IT_IS_ANNOUNCED))
    return pending_announcements


def take_announcements_that_are_due(pending_announcements, snapshot, settings, now):
    """Returns (the texts to speak now, the announcements still pending). An announcement that is
    due is spoken only if its session still has voice notifications, what it says still holds
    (announcement_still_holds), and its tab isn't in front; else it is dropped.

    Args:
        pending_announcements: PendingVoiceAnnouncement list, in the order they were added.
        snapshot: The latest ComputerSnapshot, or None.
        settings: The app's settings.
        now: The current time.
    """
    entries_by_tab_identity = build_agent_session_entries_by_tab_identity(snapshot)
    texts_to_speak = []
    announcements_still_pending = []
    for announcement in pending_announcements:
        if announcement.due_at > now:
            announcements_still_pending.append(announcement)
            continue
        entry = entries_by_tab_identity.get(announcement.tab_identity)
        if (entry is not None and session_has_voice_notifications(settings, announcement.tab_identity) and not entry.is_in_front
                and announcement_still_holds(announcement, entry)):
            texts_to_speak.append(build_announcement_text(entry, announcement.kind))
    return texts_to_speak, announcements_still_pending


def make_tool_name_speakable(tool_name):
    """Returns a tool's name as it is spoken: an MCP server's tool by its own part, underscores as
    spaces ("mcp__plugin_exa_exa__web_fetch_exa" gives "web fetch exa")."""
    if tool_name.startswith(MCP_TOOL_NAME_PREFIX):
        tool_name = tool_name.split("__")[-1]
    return tool_name.replace("_", " ").strip()


def shorten_question_for_speaking(question_text):
    """Returns the question, cut at the last space before LONGEST_SPOKEN_QUESTION_LENGTH characters when longer."""
    if len(question_text) <= LONGEST_SPOKEN_QUESTION_LENGTH:
        return question_text
    shortened_text = question_text[:LONGEST_SPOKEN_QUESTION_LENGTH]
    return shortened_text[:shortened_text.rfind(" ")] if " " in shortened_text else shortened_text


def build_announcement_text(agent_session_entry, kind):
    """Returns what is said for the agent session: for "finished", "The <name> session has
    finished"; for "question", "The <name> session has a question: <its first question>" when
    the question is known (AgentSessionEntry.question_text), else "The <name> session is asking
    for permission to use <tool>" when that tool is known, else "The <name> session has a
    question". The name is the tab row's (its tab's title)."""
    name = agent_session_entry.tab_title.strip() or agent_session_entry.agent_tool_name or "agent"
    if kind == "finished":
        return f"The {name} session has finished"
    if agent_session_entry.question_text:
        return f"The {name} session has a question: {shorten_question_for_speaking(agent_session_entry.question_text)}"
    if agent_session_entry.tool_the_permission_prompt_is_for:
        return (f"The {name} session is asking for permission to use "
                f"{make_tool_name_speakable(agent_session_entry.tool_the_permission_prompt_is_for)}")
    return f"The {name} session has a question"


def a_kokoro_voice_is_wanted(settings):
    """Returns whether the settings have voice notifications speak in a Kokoro voice: they are
    on, and the voice isn't macOS's own."""
    return settings["voice_notifications"] != "off" and settings["voice_of_voice_notifications"] != MACOS_SYSTEM_VOICE_CHOICE


def build_commands_that_speak(texts, voice_of_voice_notifications, kokoro_folder, kokoro_can_speak, say_command_path=SAY_COMMAND_PATH):
    """Returns [(command, the bytes it reads on stdin, how many of the texts it speaks)] that speak
    the texts in turn: one Kokoro helper process for all of them (kokoro_speech.main, a line each),
    in the chosen Kokoro voice once Kokoro can speak; else `say` for each, in macOS's own voice. A
    text goes in on stdin, so one that starts with "-" isn't read as an option.

    Args:
        texts: The announcements to speak.
        voice_of_voice_notifications: The voice (settings_store.VOICE_OF_VOICE_NOTIFICATIONS_CHOICES).
        kokoro_folder: Where Kokoro's files are (settings_store.KOKORO_FOLDER).
        kokoro_can_speak: Whether kokoro-onnx is installed (kokoro_speech.kokoro_is_installed) and its
            files are downloaded (kokoro_speech.kokoro_files_are_downloaded).
        say_command_path: The `say` program.
    """
    if voice_of_voice_notifications != MACOS_SYSTEM_VOICE_CHOICE and kokoro_can_speak:
        lines = "\n".join(" ".join(text.split()) for text in texts)
        return [(build_kokoro_helper_command(voice_of_voice_notifications, kokoro_folder), lines.encode(), len(texts))]
    return [([say_command_path], text.encode(), 1) for text in texts]


class VoiceAnnouncementSpeaker:
    """Speaks announcements in turn, on a thread of its own, so the app never waits for the speech
    and two announcements don't talk over each other. Each is spoken in the voice chosen when it
    was queued; those queued in the same voice while another is spoken are spoken together next,
    so a Kokoro helper process loads its model once for them."""

    def __init__(self, build_commands_that_speak_texts):
        """build_commands_that_speak_texts: given the texts and their voice, returns [(command, stdin
        bytes, how many of the texts it speaks)] to run in turn (build_commands_that_speak); called
        on the speaking thread. A command may run SECONDS_A_SPEAKING_COMMAND_MAY_RUN_PER_TEXT for
        each text it speaks."""
        self.build_commands_that_speak_texts = build_commands_that_speak_texts
        self.texts_and_voices_to_speak = queue.Queue()
        self.speaking_thread = None

    def speak(self, text, voice_of_voice_notifications):
        """Adds the text, to be spoken in that voice (settings_store.VOICE_OF_VOICE_NOTIFICATIONS_CHOICES),
        to the announcements to speak, after those before it."""
        if self.speaking_thread is None:
            self.speaking_thread = threading.Thread(target=self.speak_texts_in_turn, name="voice notifications", daemon=True)
            self.speaking_thread.start()
        self.texts_and_voices_to_speak.put((text, voice_of_voice_notifications))

    def speak_texts_in_turn(self):
        while True:
            texts_and_voices = [self.texts_and_voices_to_speak.get()]
            while not self.texts_and_voices_to_speak.empty():
                texts_and_voices.append(self.texts_and_voices_to_speak.get())
            for voice_of_voice_notifications, texts_and_voices_in_that_voice in itertools.groupby(
                    texts_and_voices, key=lambda text_and_voice: text_and_voice[1]):
                self.run_commands_that_speak([text for text, _ in texts_and_voices_in_that_voice], voice_of_voice_notifications)

    def run_commands_that_speak(self, texts, voice_of_voice_notifications):
        """Speaks the texts in turn, in the voice; a command that fails is said in the output."""
        for command, input_bytes, text_count in self.build_commands_that_speak_texts(texts, voice_of_voice_notifications):
            try:
                completed_process = subprocess.run(command, input=input_bytes, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                                   timeout=SECONDS_A_SPEAKING_COMMAND_MAY_RUN_PER_TEXT * text_count)
            except (OSError, subprocess.TimeoutExpired) as error:
                print(f"agent-command-tab: couldn't speak a voice notification ({error})", flush=True)
                continue
            if completed_process.returncode != 0:
                print(f"agent-command-tab: couldn't speak a voice notification ({os.path.basename(command[0])} "
                      f"exited with {completed_process.returncode}: "
                      f"{completed_process.stderr.decode(errors='replace').strip()[-2000:]})", flush=True)
