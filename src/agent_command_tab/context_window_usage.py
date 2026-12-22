"""How much of its context window each agent session uses, read from the end of its own
conversation file (the Tokens column, for example "425k").

- Claude Code writes a transcript, <config folder>/projects/<folder>/<session ID>.jsonl; the
  latest reply's usage (input, cache-write and cache-read tokens) is the context in use, the
  same number its status line shows as total_input_tokens.
- Codex writes ~/.codex/sessions/YYYY/MM/DD/rollout-<time>-<ID>.jsonl with "token_count"
  events whose last_token_usage.total_tokens is the context in use (find_codex_conversation_files).
- agy writes ~/.gemini/antigravity-cli/brain/<ID>/.system_generated/logs/transcript_full.jsonl
  (and transcript.jsonl, the same steps with long texts cut short), one
  record per step; each model reply has its input_tokens and cache_read_tokens, which together
  are the context in use. agy doesn't say how large its models' context windows are, so its
  share isn't shown.
- The context window's size, for the share in use ("134k (13%)" in the
  Tokens column): Codex reports it with its usage; for Claude Code it follows from the model of the
  latest reply (read_context_tokens_and_model_from_claude_code_transcript) and from the model the
  session was started with, from its arguments, environment or settings (read_claude_code_model_setting).

Only the end of a transcript is read, since transcripts reach tens of megabytes: the last
BYTES_TO_READ_FROM_THE_END bytes, or up to LARGEST_BYTE_COUNT_TO_READ_FROM_THE_END when the newest
record is longer (read_last_lines).
"""

import datetime
import glob
import json
import os
import re

from agent_command_tab.settings_store import read_json_file
from agent_command_tab.claude_code_transcript_records import (RECORD_KINDS_THAT_START_A_TURN, TURN_STARTING_NOTIFICATION_START,
                                                              classify_user_record, join_text_blocks, list_message_blocks)

BYTES_TO_READ_FROM_THE_END = 512 * 1024
CODEX_TURN_EVENT_TYPES = ("task_started", "task_complete", "turn_aborted")  # a Codex conversation file's events that start or end a turn
# A file whose newest record is longer than this many bytes gives no lines (read_last_lines).
LARGEST_BYTE_COUNT_TO_READ_FROM_THE_END = 16 * 1024 * 1024
CLAUDE_CODE_CONTEXT_WINDOW_TOKENS = 200_000
CLAUDE_CODE_1M_CONTEXT_WINDOW_TOKENS = 1_000_000
# The newest version in each Claude model family whose context window is 200k unless chosen with
# the "[1m]" suffix, from Claude Code 2.1.314's built-in model list. Newer models, and models not
# listed, have a 1M window.
NEWEST_CLAUDE_MODEL_VERSIONS_WITH_A_200K_CONTEXT_WINDOW = {"opus": (4, 6), "sonnet": (4, 6), "haiku": (4, 5)}
# "claude-opus-4-6", "claude-haiku-4-5-20251001", "claude-opus-4-20250514" (4.0): a minor version
# has one or two digits, so a date isn't taken for one.
CLAUDE_MODEL_FAMILY_AND_VERSION_PATTERN = re.compile(r"claude-(opus|sonnet|haiku)-(\d+)(?:-(\d{1,2}))?(?!\d)")


def read_last_lines(file_path, byte_count=BYTES_TO_READ_FROM_THE_END):
    """Returns the file's last complete lines within its last byte_count bytes, newest first. What
    follows the file's last newline is a line the agent is still writing, and is left out. When
    those bytes hold no complete line, as when the newest record is a large tool result, it reads
    four times as many, up to LARGEST_BYTE_COUNT_TO_READ_FROM_THE_END."""
    while True:
        try:
            with open(file_path, "rb") as file:
                file.seek(0, os.SEEK_END)
                size = file.tell()
                file.seek(max(0, size - byte_count))
                text = file.read().decode(errors="replace")
        except OSError:
            return []
        # Only "\n" ends a line: JSON leaves U+2028 and U+0085 inside strings, which splitlines() would split at.
        lines = text.split("\n")[:-1]  # without what follows the last newline: nothing, or a line still being written
        if size > byte_count:
            lines = lines[1:]  # the first line was cut
        lines = [line for line in lines if line]
        if lines or size <= byte_count or byte_count >= LARGEST_BYTE_COUNT_TO_READ_FROM_THE_END:
            return list(reversed(lines))
        byte_count = min(byte_count * 4, LARGEST_BYTE_COUNT_TO_READ_FROM_THE_END)


def read_last_records(file_path):
    """Yields the JSON objects of a conversation file's last complete lines (read_last_lines),
    newest first, skipping lines that are not JSON objects."""
    for line in read_last_lines(file_path):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            yield record


def read_context_tokens_and_model_from_claude_code_transcript(file_path):
    """Returns (the tokens in context after the latest reply in a Claude Code transcript, or after
    the latest compaction (/compact, or an automatic one) when no reply came since; the model of
    the latest reply, for example "claude-opus-5-5", without the "[1m]" suffix it may have been
    chosen with), each None when the file's end doesn't tell. Both come from one reading of the
    file's end, each from the newest record that has it: after a compaction, the tokens come
    from its record and the model from the reply before it."""
    context_tokens = model = None
    for record in read_last_records(file_path):
        if record.get("isSidechain"):
            continue  # a subagent's record, whose context and model aren't the main agent's
        if context_tokens is None and record.get("type") == "system" and record.get("subtype") == "compact_boundary":
            post_compaction_tokens = (record.get("compactMetadata") or {}).get("postTokens")
            if isinstance(post_compaction_tokens, int):
                context_tokens = post_compaction_tokens
        message = (record.get("message") or {}) if record.get("type") == "assistant" else {}
        if message.get("model") == "<synthetic>":
            continue  # Claude Code writes errors (API errors, spend limits) as replies with all-zero usage
        if model is None and isinstance(message.get("model"), str):
            model = message["model"]
        usage = message.get("usage")
        if context_tokens is None and isinstance(usage, dict):
            # No tokens (an all-zero usage) leaves the size to an earlier reply.
            context_tokens = (usage.get("input_tokens", 0) + usage.get("cache_creation_input_tokens", 0)
                              + usage.get("cache_read_input_tokens", 0)) or None
        if context_tokens is not None and model is not None:
            break
    return context_tokens, model


def read_context_tokens_and_context_window_tokens_from_codex_conversation_file(file_path):
    """Returns (the tokens in context after the latest turn in a Codex conversation file, the size
    of the context window Codex reports with its usage: model_context_window, for example
    258400), each None when no "token_count" event in the file's end has it. Each comes from the
    newest event that has it, since an event may lack either (a report of the rate limits only
    has neither)."""
    context_tokens = context_window_tokens = None
    for record in read_last_records(file_path):
        payload = record.get("payload")
        if not (isinstance(payload, dict) and payload.get("type") == "token_count"):
            continue
        info = payload.get("info") or {}
        last_token_usage = info.get("last_token_usage") or {}
        if context_tokens is None and "total_tokens" in last_token_usage:
            context_tokens = last_token_usage["total_tokens"]
        model_context_window = info.get("model_context_window")
        if context_window_tokens is None and isinstance(model_context_window, int) and model_context_window > 0:
            context_window_tokens = model_context_window
        if context_tokens is not None and context_window_tokens is not None:
            break
    return context_tokens, context_window_tokens


def read_context_tokens_from_agy_transcript(file_path):
    """Returns the tokens in context at the latest model reply in an agy transcript (its
    input_tokens, which leave out the cached part, plus its cache_read_tokens), or None.
    Checked with agy 1.5.9: a reply's record is {"type": "PLANNER_RESPONSE", "model":
    "gemini-4-carbon-medium", "input_tokens": 2402, "cache_read_tokens": 7773, "output_tokens": 357, ...}."""
    for record in read_last_records(file_path):
        input_tokens = record.get("input_tokens")
        if isinstance(input_tokens, int):
            cache_read_tokens = record.get("cache_read_tokens")
            return input_tokens + (cache_read_tokens if isinstance(cache_read_tokens, int) else 0)
    return None


def read_claude_code_model_setting(process_arguments, process_environment, config_folder):
    """Returns the model a Claude Code session was started with, as far as these three tell, the
    first that names one: its `--model` argument, else its ANTHROPIC_MODEL environment variable,
    else the "model" in its config folder's settings.json (for example "opus[1m]"), else None.
    Claude Code also takes a "model" from a project's own settings (.claude/settings.local.json and
    .claude/settings.json in the project's folder), ahead of its config folder's, and from /model
    typed in the session; those aren't read, so the 1M window of a model chosen only there with
    "[1m]" is taken for the model's usual 200k until the context holds more than that
    (choose_claude_code_context_window_tokens). Its transcript names the
    model without saying whether its context window is the 1M one.

    Args:
        process_arguments, process_environment: The Claude Code process's (read_process_arguments_and_environment).
        config_folder: The config folder it runs with (the default one's path for the default).
    """
    for index, argument in enumerate(process_arguments):
        if argument == "--model" and index + 1 < len(process_arguments):
            return process_arguments[index + 1]
        if argument.startswith("--model="):
            return argument.partition("=")[2]
    if process_environment.get("ANTHROPIC_MODEL"):
        return process_environment["ANTHROPIC_MODEL"]
    model = (read_json_file(os.path.join(config_folder, "settings.json"), dict) or {}).get("model")
    return model if isinstance(model, str) else None


def claude_model_has_a_200k_context_window(model):
    """Returns whether a Claude model's context window is 200k unless chosen with the "[1m]"
    suffix: a Claude 3 model, or one up to NEWEST_CLAUDE_MODEL_VERSIONS_WITH_A_200K_CONTEXT_WINDOW
    in its family, in its Bedrock and Vertex spellings too ("us.anthropic.claude-opus-4-6-v1")."""
    if "claude-3-" in model:
        return True
    match = CLAUDE_MODEL_FAMILY_AND_VERSION_PATTERN.search(model)
    return bool(match) and (int(match[2]), int(match[3] or 0)) <= NEWEST_CLAUDE_MODEL_VERSIONS_WITH_A_200K_CONTEXT_WINDOW[match[1]]


def choose_claude_code_context_window_tokens(model_setting, model, context_tokens):
    """Returns the size of a Claude Code session's context window: 1M for a model chosen with the
    "[1m]" suffix, once the context holds more than 200k tokens (a 1M model chosen some other
    way), or when its latest reply's model isn't one with a 200k window
    (claude_model_has_a_200k_context_window), else 200k; None when neither the setting nor the
    size settles it and no reply's model is known (the file's end holds no reply, after a large
    paste say), so the core keeps the size it had.

    Args:
        model_setting: The model the session was started with (read_claude_code_model_setting), or None.
        model: The model of its latest reply (read_context_tokens_and_model_from_claude_code_transcript), or None.
        context_tokens: The tokens in its context, or None.
    """
    if (model_setting or "").lower().endswith("[1m]") or (context_tokens or 0) > CLAUDE_CODE_CONTEXT_WINDOW_TOKENS:
        return CLAUDE_CODE_1M_CONTEXT_WINDOW_TOKENS
    if model is None:
        return None
    if not claude_model_has_a_200k_context_window(model):
        return CLAUDE_CODE_1M_CONTEXT_WINDOW_TOKENS
    return CLAUDE_CODE_CONTEXT_WINDOW_TOKENS


def read_turn_started_at_from_claude_code_transcript(file_path):
    """Returns when the current turn began: the newest record that starts a turn (a prompt, a
    typed command or a background task's notification; claude_code_transcript_records), or
    None if none is in the file's end."""
    for record in read_last_records(file_path):
        if (classify_user_record(record, list_message_blocks(record)) in RECORD_KINDS_THAT_START_A_TURN
                and parse_iso_time(record.get("timestamp"))):
            return parse_iso_time(record.get("timestamp"))
    return None


def read_whether_the_turn_only_took_note_of_a_background_task_from_claude_code_transcript(file_path):
    """Returns whether the current turn, or the last one while none is under way, began with a
    background task's notification, which Claude Code sends as a turn of its own once a task it
    left running ends (rather than with a prompt, a typed command or another session's message),
    and the agent called no tool in it, a subagent's calls aside; None if no record that starts a
    turn is in the file's end (a long turn's)."""
    the_agent_called_a_tool = False
    for record in read_last_records(file_path):
        blocks = list_message_blocks(record)
        if classify_user_record(record, blocks) in RECORD_KINDS_THAT_START_A_TURN:
            return join_text_blocks(blocks).lstrip().startswith(TURN_STARTING_NOTIFICATION_START) and not the_agent_called_a_tool
        the_agent_called_a_tool = the_agent_called_a_tool or (
            record.get("type") == "assistant" and not record.get("isSidechain")
            and any(block.get("type") == "tool_use" for block in blocks))
    return None


def read_turn_started_at_from_codex_conversation_file(file_path):
    """Returns when the current turn began (the newest "task_started" event), or None."""
    for record in read_last_records(file_path):
        payload = record.get("payload")
        if isinstance(payload, dict) and payload.get("type") == "task_started" and parse_iso_time(record.get("timestamp")):
            return parse_iso_time(record.get("timestamp"))
    return None


def read_turn_is_under_way_from_codex_conversation_file(file_path):
    """Returns whether a turn is under way: True when the newest turn event in the file's end is a
    "task_started", False when it is the "task_complete" Codex writes as each turn ends (or a
    "turn_aborted"), None when there is neither."""
    for record in read_last_records(file_path):
        payload = record.get("payload")
        if record.get("type") == "event_msg" and isinstance(payload, dict) and payload.get("type") in CODEX_TURN_EVENT_TYPES:
            return payload["type"] == "task_started"
    return None


def find_claude_code_transcript(claude_config_folders, claude_session_id):
    """Returns the path of a Claude Code session's transcript, or None if it isn't found."""
    for config_folder in claude_config_folders:
        matches = glob.glob(os.path.join(glob.escape(config_folder), "projects", "*", glob.escape(claude_session_id) + ".jsonl"))
        if matches:
            return matches[0]
    return None


def codex_session_header_comes_from_a_terminal_session(header):
    """Returns whether a Codex conversation file's session_meta header is that of a session run in
    a terminal: source "cli", or, since Codex 0.165 runs its terminal sessions through its shared
    background server, source "vscode" with originator "codex-tui". Not the header of `codex exec`
    (source "exec"), of a subagent such as the auto-review helper (source {"subagent": ...}, whose
    originator is "codex-tui" too when a terminal session started it), or of the VS Code extension."""
    return header.get("source") == "cli" or codex_session_header_says_it_runs_in_the_shared_server(header)


def codex_session_header_says_it_runs_in_the_shared_server(header):
    """Returns whether a Codex conversation file's session_meta header is that of a terminal session
    run through Codex's shared background server (`codex app-server`, since Codex 0.165): source
    "vscode" with originator "codex-tui". That server, not the codex process in the tab, runs the
    session's turns and commands."""
    return header.get("source") == "vscode" and header.get("originator") == "codex-tui"


def find_codex_conversation_file_by_id(codex_sessions_folder, conversation_id):
    """Returns the file of the Codex conversation with this ID, whichever day folder holds it (its
    name ends in the ID), or None when the sessions folder has none."""
    return min(glob.glob(os.path.join(glob.escape(codex_sessions_folder), "*", "*", "*",
                                      f"rollout-*{glob.escape(conversation_id)}.jsonl")), default=None)


def find_codex_conversation_files(codex_sessions_folder, agent_started_at, agent_working_folder, now,
                                  agent_resumed_a_conversation=False, resumed_conversation_file=None):
    """Returns the files that may be a Codex session's conversation, most recently written first;
    empty before the first prompt (Codex writes the file then, and doesn't keep it open, so lsof
    can't find it), unless the process was started to resume a conversation its arguments name.

    They are the rollout-*.jsonl files in the day folders (YYYY/MM/DD, local time) from the
    agent's start to today whose first line, the session_meta header, is a terminal session's
    (codex_session_header_comes_from_a_terminal_session), names the
    agent's folder, and starts no earlier than the agent process. The first is the current
    conversation (Codex's /new starts another). Two Codex sessions in one folder can't be
    told apart (a known limit), so callers that must be sure check that there is only one.

    `codex resume` goes on writing the earlier conversation's file, which stays in its own day
    folder with its own header: once written since the process started, it fits whatever start
    its header names. It is resumed_conversation_file for a process whose arguments name its
    conversation, and the day folders since the process started are searched as well, for a
    conversation it starts later. Until the process writes to that file (Codex does so only
    with the next prompt), the file fits only while no other file does: it is the conversation
    the process shows from its start, and another file that fits means the process has gone on
    to a new conversation since (/new or /clear) and left the resumed one without a prompt.
    Only for a resume that names none (`codex resume --last`, or its picker) is every day
    folder searched, any file written since the process started fitting: that lists and checks
    every conversation file Codex has kept, and finds none before the process's next prompt.

    Args:
        codex_sessions_folder: Codex's sessions folder ($CODEX_HOME/sessions).
        agent_started_at: When the agent process started.
        agent_working_folder: The agent process's current folder.
        now: The current time.
        agent_resumed_a_conversation: Whether the agent process was started with `codex resume`.
        resumed_conversation_file: The file of the conversation its arguments name
            (find_codex_conversation_file_by_id), or None when they name none or it isn't found.
    """
    resumed_conversation_is_not_known = agent_resumed_a_conversation and resumed_conversation_file is None
    if resumed_conversation_is_not_known:
        paths = glob.glob(os.path.join(glob.escape(codex_sessions_folder), "*", "*", "*", "rollout-*.jsonl"))
    else:
        paths = [resumed_conversation_file] if resumed_conversation_file is not None else []
        day = datetime.date.fromtimestamp(agent_started_at)
        while day <= datetime.date.fromtimestamp(now):
            day_folder = os.path.join(codex_sessions_folder, f"{day.year:04d}", f"{day.month:02d}", f"{day.day:02d}")
            paths += glob.glob(os.path.join(glob.escape(day_folder), "rollout-*.jsonl"))
            day += datetime.timedelta(days=1)
    candidates = []
    for path in dict.fromkeys(paths):  # once each: a conversation resumed on the day it began is in those day folders too
        try:
            modified_at = os.path.getmtime(path)
        except OSError:
            continue
        if modified_at >= agent_started_at or path == resumed_conversation_file:
            candidates.append((modified_at, path))
    conversation_files = []
    for modified_at, path in sorted(candidates, reverse=True):
        header = read_codex_session_header(path)
        if (codex_session_header_comes_from_a_terminal_session(header) and header.get("cwd") == agent_working_folder
                and (resumed_conversation_is_not_known or path == resumed_conversation_file
                     or parse_iso_time(header.get("timestamp")) >= agent_started_at - 5)
                # A file not written since the process started is the one its arguments name, the
                # last of the candidates: it fits only when none of those written since does.
                and (modified_at >= agent_started_at or not conversation_files)):
            conversation_files.append(path)
    return conversation_files


def read_codex_session_header(file_path):
    """Returns the session_meta payload from a Codex conversation file's first line, or {}."""
    try:
        with open(file_path) as file:
            record = json.loads(file.readline())
    except (OSError, ValueError):
        return {}
    return record.get("payload") or {} if isinstance(record, dict) and record.get("type") == "session_meta" else {}


def parse_iso_time(text):
    """Returns seconds since the epoch for "2026-10-19T02:14:42.315Z", or 0 if it can't be read."""
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return 0


def format_token_count(token_count):
    """Returns a short token count: "425k", or "1.2M" from 999,500 up (which "k" would round to "1000k")."""
    if token_count >= 999_500:
        return f"{token_count / 1_000_000:.1f}M"
    return f"{round(token_count / 1000)}k"
