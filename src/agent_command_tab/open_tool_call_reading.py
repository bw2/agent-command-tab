"""The tool call an agent session is waiting on, if any, read from the end of its own
conversation file, the same file the context size comes from (context_window_usage). It names
the tool a working session waits on: a tool call open for a while shows as "running"
(snapshot_builder.choose_tool_the_agent_is_waiting_on), and the question an asking Claude Code
session put to the user, which its voice notification reads out (voice_notifications).
"""

from agent_command_tab.claude_code_transcript_records import (RECORD_KINDS_THAT_START_A_TURN, classify_user_record,
                                                              list_message_blocks)
from agent_command_tab.context_window_usage import CODEX_TURN_EVENT_TYPES, parse_iso_time, read_last_records

# The Claude Code tool whose call asks the user questions, each with choices to pick from.
CLAUDE_CODE_QUESTION_TOOL_NAME = "AskUserQuestion"


def build_open_tool_call_fields(open_tool_name, open_tool_started_at, open_tool_question_text=""):
    """Returns the dict the readers below return."""
    return {"open_tool_name": open_tool_name, "open_tool_started_at": open_tool_started_at,
            "open_tool_question_text": open_tool_question_text}


def read_first_question_of_claude_code_question_tool_call(tool_use_block):
    """Returns the text of the first question in a call of Claude Code's AskUserQuestion tool
    (its input's "questions" list, each a dict with a "question"), with its spaces and line breaks
    run together; "" for a call of another tool, or one without a question in that shape."""
    if tool_use_block.get("name") != CLAUDE_CODE_QUESTION_TOOL_NAME:
        return ""
    tool_input = tool_use_block.get("input")
    questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
    first_question = questions[0] if isinstance(questions, list) and questions else None
    question_text = first_question.get("question") if isinstance(first_question, dict) else None
    return " ".join(question_text.split()) if isinstance(question_text, str) else ""


def read_record_time(record):
    """Returns a conversation file record's "timestamp", which Claude Code and Codex both write in
    ISO 8601 ("2026-10-28T11:12:04.784Z"), as seconds since 1970, or None without a readable one.
    parse_iso_time reads the trailing "Z", which datetime.fromisoformat does only from Python 3.11."""
    return parse_iso_time(record.get("timestamp")) or None


def read_open_tool_call_from_claude_code_transcript(file_path):
    """Returns the open tool call at the end of a Claude Code transcript.

    Records are read newest first, back to the start of the current turn. Each assistant record
    holds one block (text, thinking or tool_use); a tool_use is open while no later user record
    holds its tool_result and the agent has written no text since. Which user records start a
    turn is claude_code_transcript_records.classify_user_record's rule: a prompt, a slash command
    or skill the user typed, or a notification (a background task's, or another session's message).

    Returns:
        {"open_tool_name": str, "open_tool_started_at": float or None, "open_tool_question_text":
        str}: the open call's tool, when its record was written (read_record_time), and the first
        question of an open AskUserQuestion call (read_first_question_of_claude_code_question_tool_call);
        "", None and "" when no call is open.
    """
    answered_tool_use_ids = set()
    for record in read_last_records(file_path):
        if record.get("isSidechain"):
            continue
        blocks = list_message_blocks(record)
        user_record_kind = classify_user_record(record, blocks)
        if user_record_kind == "tool_result":
            answered_tool_use_ids |= {block.get("tool_use_id") for block in blocks if block.get("type") == "tool_result"}
        elif user_record_kind in RECORD_KINDS_THAT_START_A_TURN:
            break
        elif record.get("type") == "assistant":
            for block in reversed(blocks):
                if block.get("type") == "text" and str(block.get("text") or "").strip():
                    return build_open_tool_call_fields("", None)  # it wrote text after its last call
                if block.get("type") == "tool_use" and block.get("id") not in answered_tool_use_ids:
                    return build_open_tool_call_fields(block.get("name") or "tool", read_record_time(record),
                                                       read_first_question_of_claude_code_question_tool_call(block))
    return build_open_tool_call_fields("", None)


def join_codex_item_texts(item):
    """Returns the text of a Codex 0.163 UserMessage or AgentMessage item (its "text" or "Text" parts)."""
    content = item.get("content")
    return "\n".join(str(part.get("text") or "") for part in content if isinstance(part, dict)
                     and str(part.get("type")).lower() == "text") if isinstance(content, list) else ""


def read_codex_message_text(record):
    """Returns the text of a Codex conversation file record that holds the user's prompt or the
    agent's reply: an "item_completed" event with a UserMessage or AgentMessage item (Codex 0.163
    on), or a "user_message" or "agent_message" event (earlier versions); "" for any other record."""
    payload = record.get("payload")
    if record.get("type") != "event_msg" or not isinstance(payload, dict):
        return ""
    if payload.get("type") in ("user_message", "agent_message"):
        return str(payload.get("message") or "")
    item = payload.get("item") if payload.get("type") == "item_completed" else None
    return join_codex_item_texts(item) if isinstance(item, dict) and item.get("type") in ("UserMessage", "AgentMessage") else ""


def read_open_tool_call_from_codex_conversation_file(file_path):
    """Returns the open tool call at the end of a Codex conversation file (rollout-*.jsonl).

    Records are read newest first, back to the last prompt: an "item_completed" event with a
    UserMessage item (Codex 0.163) or a "user_message" event (earlier versions). They are read no
    further back than the newest event that starts or ends a turn (CODEX_TURN_EVENT_TYPES) either:
    Codex writes a turn's start a moment before its prompt, and a call left unanswered in a turn
    that is over isn't one the agent waits on. A function_call
    or custom_tool_call of any kind (also one without a command, such as a wait on a command that
    runs) is open while no later output record has its call_id and the agent has said nothing
    since (an AgentMessage item or an "agent_message" event).

    Returns:
        The dict read_open_tool_call_from_claude_code_transcript returns.
    """
    answered_call_ids = set()
    for record in read_last_records(file_path):
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        payload_type = payload.get("type")
        if record.get("type") == "event_msg":
            if payload_type in CODEX_TURN_EVENT_TYPES or read_codex_message_text(record).strip():
                break
        elif record.get("type") == "response_item":
            if payload_type in ("function_call_output", "custom_tool_call_output"):
                answered_call_ids.add(payload.get("call_id"))
            elif payload_type in ("function_call", "custom_tool_call") and payload.get("call_id") not in answered_call_ids:
                return build_open_tool_call_fields(payload.get("name") or "tool", read_record_time(record))
    return build_open_tool_call_fields("", None)
