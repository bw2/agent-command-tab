"""What every agent tool adapter provides."""

import os
import re

from agent_command_tab.settings_store import split_command_line_into_words, split_off_the_environment_settings_of_launch_command

SHELL_PROGRAM_NAMES = {"sh", "bash", "zsh", "fish", "dash", "ksh", "tcsh", "csh", "nu", "xonsh", "elvish"}
# The slash command that ends the conversation and starts a new one: the menu asks first, and
# the core then forgets the old conversation's readings.
COMMAND_THAT_STARTS_A_NEW_CONVERSATION = "/clear"
# The slash commands of Claude Code and Codex alike, in menu order.
COMPACT_AND_CLEAR_SLASH_COMMANDS = ("/compact", COMMAND_THAT_STARTS_A_NEW_CONVERSATION)
# How other agent sessions send a tool's sessions messages ("Talk to Each Other"): Claude Code's SendMessage
# tool, addressed by the session's name, which only Claude
# Code sessions have; or `codex queue --thread <conversation ID>`, which any agent with a shell can run.
MESSAGES_THROUGH_THE_SEND_MESSAGE_TOOL = "send_message_tool"
MESSAGES_THROUGH_CODEX_QUEUE = "codex_queue"
def remove_environment_settings_from_launch_command(launch_command, variable_name):
    """Returns the launch command without the <variable_name>=... words in front of its program
    (CLAUDE_CONFIG_DIR, CODEX_HOME), keeping its other environment settings, so a setting put in
    front of it isn't overridden by the launch command's own."""
    environment_settings, rest = split_off_the_environment_settings_of_launch_command(launch_command)
    return "".join(match.group(0) for match in environment_settings if match.group(1) != variable_name) + rest


def split_command_line_into_program_names(command_line):
    """Returns the base names of the words of a command line, for matching against tool names.

    A login shell's leading "-" (for example "-bash") is removed. Unbalanced quotes fall back to
    splitting on spaces.

    Args:
        command_line: iTerm2's `commandLine` variable for a session, or None.

    Returns:
        A list of base names, possibly empty.
    """
    return [os.path.basename(word).lstrip("-") for word in split_command_line_into_words(command_line)]


def command_line_runs_a_shell(command_line):
    """Returns whether the foreground job described by command_line is a plain shell."""
    program_names = split_command_line_into_program_names(command_line)
    return bool(program_names) and program_names[0] in SHELL_PROGRAM_NAMES


def command_line_is_a_shell_with_no_script_or_command(command_line):
    """Returns whether the foreground job described by command_line is a shell started with
    nothing to run (`-zsh`, `/bin/bash`, `zsh -l`, `bash --login`), so it waits at its prompt for
    what is typed into it. Unlike command_line_runs_a_shell, not `bash job.sh` or `zsh -c '...'`; a
    script with a `#!/bin/bash` line runs as `/bin/bash ./job.sh`. To be safe, any option other
    than login and interactive (-l, -i, --login, --interactive) counts as running something."""
    return command_line_runs_a_shell(command_line) and all(
        word in ("--login", "--interactive") or re.fullmatch(r"-[il]+", word)
        for word in split_command_line_into_words(command_line)[1:])


class AgentToolAdapter:
    """Describes one agent tool. Subclasses set the class attributes and may override methods.

    Attributes:
        agent_tool_name: The name shown in the list, for example "Claude Code".
        permission_dialog_screen_patterns: Compiled patterns that all appear while the tool's
            permission dialog is showing; empty when the tool's own status already covers it.
        interrupted_turn_screen_pattern: Compiled pattern for the line the tool prints when a
            permission prompt is denied or the turn is interrupted, or None.
        helper_process_names: Names of processes the tool starts for itself during a turn, which
            are not commands the agent waits on (agent_process_tree).
        slash_commands: The commands the tab's right-click menu may type into the tool, in menu
            order ("/compact", "/clear"); empty when the tool has none, or its input box can't be
            read. The menu lists every built-in tool's commands and enables these.
        input_line_marker: The character that starts the tool's input line ("❯"), for
            screen_readings.input_area_is_empty; None when unknown.
        input_area_end_pattern: Compiled pattern of the line just below the input area.
        seconds_before_enter: The pause between a typed command and its Enter, so the tool
            doesn't take the two as one paste.
        working_screen_pattern: Compiled pattern of screen text the tool shows only while a turn
            runs, which tells whether a session whose row has no state (a tool that reports
            none) waits at its prompt; None when unknown.
        queues_slash_commands_typed_during_a_turn: Whether a slash command typed into the tool's
            input box during a turn waits in the tool's own queue and runs when the turn ends,
            rather than being refused (Codex 0.155.1: "'/compact' is disabled while a task is in progress").
        slash_command_refused_during_a_turn_pattern: Compiled pattern of the line the tool prints
            when it refuses a slash command typed during a turn, so the command can be typed again
            later; None when the tool prints none.
        how_other_agent_sessions_send_it_messages: MESSAGES_THROUGH_THE_SEND_MESSAGE_TOOL,
            MESSAGES_THROUGH_CODEX_QUEUE, or None when other sessions have no way to.
        can_resume_conversations: Whether a saved session of the tool can be resumed later
            (build_launch_command_to_resume; Save session).
        permission_prompts_are_for_the_open_tool_call: Whether, while the tool asks for permission,
            the open tool call its conversation file shows (read_open_tool_call) is the call the
            permission is for, under a name a person knows ("Bash"), so a voice notification can
            name it (voice_notifications).
    """

    agent_tool_name = ""
    permission_dialog_screen_patterns = ()
    interrupted_turn_screen_pattern = None
    helper_process_names = frozenset()
    slash_commands = ()
    input_line_marker = None
    input_area_end_pattern = None
    seconds_before_enter = 0.15
    working_screen_pattern = None
    queues_slash_commands_typed_during_a_turn = False
    slash_command_refused_during_a_turn_pattern = None
    how_other_agent_sessions_send_it_messages = None
    can_resume_conversations = False
    permission_prompts_are_for_the_open_tool_call = False

    async def find_conversation_id(self, agent_process_id, claude_agent_record):
        """Returns the ID of the conversation the agent process is in, or None if unknown.

        Args:
            agent_process_id: The agent's process ID (iTerm2's jobPid).
            claude_agent_record: The process's record from `claude agents --json`, or None.
        """
        return None

    async def find_conversation_ids_it_may_be_in(self, agent_process_id):
        """Returns the IDs of the conversations the agent process may be in when find_conversation_id
        can't tell which one it is in: none, unless the tool overrides it."""
        return []

    async def find_conversation_file(self, agent_process_id, claude_agent_record, claude_config_folders):
        """Returns the path of the file the tool writes the conversation to, or None if unknown.
        Runs on the core's event loop, so a lookup that reads folders or files does that in a
        worker thread (asyncio.to_thread).

        Args:
            agent_process_id: The agent's process ID (iTerm2's jobPid).
            claude_agent_record: The process's record from `claude agents --json`, or None.
            claude_config_folders: Folders that may hold Claude Code transcripts.
        """
        return None

    def find_conversation_file_by_id(self, conversation_id, claude_config_folders, claude_config_folder=None, codex_home_folder=None):
        """Returns the path of the file that holds the conversation with this ID, which no process
        may be in any more (a saved session's), or None when the tool keeps none or it is gone.
        It looks through folders, so the core calls it in a worker thread.

        Args:
            conversation_id: The conversation's ID, as find_conversation_id gave it.
            claude_config_folders: Folders that may hold Claude Code transcripts.
            claude_config_folder: The Claude Code config folder the session ran with, or None for the default.
            codex_home_folder: The CODEX_HOME a Codex session ran with, or None when not known.
        """
        return None

    async def find_whether_no_message_was_sent_in_its_conversation(self, agent_process_id):
        """Returns True when the tool's own files show that the agent process has had no message
        in the conversation it is in (it has none yet, or one with no message), which makes its
        row "new"; False when they show one; None when the tool's files can't tell, as for Claude
        Code, whose hooks tell instead. Asked only while find_conversation_file finds no file."""
        return None

    def read_context_tokens_and_context_window_tokens(self, conversation_file_path, agent_process_id, claude_agent_record,
                                                      context_tokens_read_before):
        """Returns (how many tokens the conversation's context holds, the size of the session's
        context window, for the share of it in use), from the conversation's file, each None if
        unknown. Read together, since a tool may report both in one record. The core calls this,
        and read_turn_started_at, in a worker thread.

        Args:
            conversation_file_path: The conversation's file.
            agent_process_id: The agent's process ID.
            claude_agent_record: The process's record from `claude agents --json`, or None.
            context_tokens_read_before: The context tokens an earlier reading of the file gave, or
                None: the size a window that depends on it goes by when the file's end now holds
                no usage (after one huge line).
        """
        return None, None

    def read_turn_started_at(self, conversation_file_path):
        """Returns when the current turn began, from the conversation file, or None."""
        return None

    def read_turn_is_under_way(self, conversation_file_path):
        """Returns whether the conversation file shows a turn under way, or None when it can't
        tell. Called in a worker thread."""
        return None

    def read_whether_the_turn_only_took_note_of_a_background_task(self, conversation_file_path):
        """Returns whether the current or last turn began with the notification of a background
        task that ended and the agent called no tool in it, from the conversation file, or None
        when it can't tell. Called in a worker thread."""
        return None

    def read_turns_run_outside_the_tab(self, conversation_file_path, agent_process_id):
        """Returns whether the turns and commands of the agent process's conversation run in a
        process outside the tab (Codex's shared background server), which a pause of the tab's
        processes can't stop. Called in a worker thread.

        Args:
            conversation_file_path: The conversation's file.
            agent_process_id: The agent's process ID.
        """
        return False

    def read_open_tool_call(self, conversation_file_path):
        """Returns the tool call the agent waits on, from the end of the conversation file
        (open_tool_call_reading), or None. Called in a worker thread."""
        return None

    def read_last_message_at(self, conversation_file_path):
        """Returns when the last message of the conversation was written, from the end of the
        conversation file (last_message_time_reading), or None when it isn't known. Called in a
        worker thread."""
        return None

    def extract_search_texts_from_conversation_record(self, record):
        """Returns the texts of one decoded line of the conversation file that the list's search
        box looks through: prompts, replies and the commands the agent ran
        (conversation_search_texts). Called in a worker thread."""
        return []

    def build_launch_command_for_a_copy(self, launch_command, conversation_id, claude_agent_record=None, codex_home_folder=None):
        """Returns the command that starts a copy of a session (Duplicate): one that continues a
        copy of the conversation where the tool can fork it, else a fresh session.

        Args:
            launch_command: The tool's launch command from the settings.
            conversation_id: From find_conversation_id, or None.
            claude_agent_record: The original's record from `claude agents --json`, or None.
            codex_home_folder: For Codex, the original's CODEX_HOME, or None when not known.
        """
        return launch_command

    def build_launch_command_to_resume(self, launch_command, conversation_id, claude_config_folder=None, codex_home_folder=None):
        """Returns the command that resumes a saved conversation (can_resume_conversations only).
        Each tool uses its own folder argument, if any.

        Args:
            launch_command: The tool's launch command from the settings.
            conversation_id: The saved conversation's ID.
            claude_config_folder: The Claude Code config folder it ran with, or None for the default.
            codex_home_folder: The CODEX_HOME a Codex conversation ran with, or None when not known
                (the launch command's own then applies).
        """
        raise NotImplementedError

    def find_codex_home_folder_of_process(self, agent_process_id):
        """Returns the CODEX_HOME of a Codex process (codex.CodexAdapter's); None for other tools."""
        return None

    def matches_command_line(self, command_line):
        """Returns whether a tab whose foreground job has this command line runs this tool.

        Args:
            command_line: iTerm2's `commandLine` variable, for example "claude --model haiku".
        """
        raise NotImplementedError

    def name_agent_tool_for_command_line(self, command_line):
        """Returns the tool name shown for a tab with this command line (the generic adapter overrides it)."""
        return self.agent_tool_name
