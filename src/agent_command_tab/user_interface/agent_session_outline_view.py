"""The shared list of monitors, windows and agent session tabs.

Three instances exist (dropdown, sidebar and list window), each with its own NSOutlineView,
expanded rows, open tab rows and selection, fed the same snapshots. Main thread only.

How snapshots are applied without breaking expansion, renames or drags:
- one OutlineListItem per (kind, ID) lives as long as that ID exists, so expansion and
  selection, which NSOutlineView tracks by item identity, survive updates;
- when the rows' structure (which rows, in which order) is unchanged, the items'
  entries are replaced and only the visible rows are redrawn; when rows came, went or moved
  within their parent (Hide Idle, Show Idle, the search, a terminal tab opening or closing, a
  sort), just those are removed, moved and inserted (update_rows_in_place); otherwise (rows
  changing parent, as when monitor rows come or go, or a row getting its first rows below it or
  losing its last, as a tab row does when its process rows open or close) the outline view is
  reloaded and the expansion and selection are restored from the controller's own records;
- while a rename or a drag is in progress, or the button is held down on a row or on a row's
  own button, snapshots are held and the newest is applied when that ends.
"""

import collections
import time
import traceback

import objc
from AppKit import (NSAnimationContext, NSApp, NSAttributedString, NSBackgroundStyleNormal, NSBezierPath, NSCarriageReturnCharacter,
                    NSColor, NSCursor, NSDeleteCharacter, NSDeleteFunctionKey, NSDragOperationMove, NSDragOperationNone,
                    NSEnterCharacter, NSEventModifierFlagCommand, NSEventModifierFlagControl, NSEventModifierFlagOption,
                    NSFont, NSFontAttributeName,
                    NSFontWeightBold, NSFontWeightMedium, NSFontWeightRegular, NSFontWeightSemibold, NSForegroundColorAttributeName,
                    NSGraphicsContext, NSImage,
                    NSImageOnly, NSImageScaleNone, NSImageSymbolConfiguration,
                    NSImageView, NSInsetRect, NSLeftArrowFunctionKey, NSLineBreakByTruncatingTail, NSLineBreakByWordWrapping,
                    NSMakeRect, NSMenu, NSMenuItem, NSMouseInRect, NSMutableAttributedString, NSMutableParagraphStyle, NSOutlineView,
                    NSParagraphStyleAttributeName, NSPasteboardItem, NSRightArrowFunctionKey,
                    NSTableCellView, NSTableColumn, NSTableColumnAutoresizingMask, NSTableRowView, NSTableViewAnimationEffectNone,
                    NSTableViewLastColumnOnlyAutoresizingStyle, NSTableViewSelectionHighlightStyleRegular,
                    NSTableViewStylePlain, NSTextAlignmentCenter, NSTextAlignmentLeft, NSTextAlignmentRight, NSTextField,
                    NSTrackingActiveAlways, NSTrackingArea, NSTrackingCursorUpdate, NSTrackingInVisibleRect,
                    NSTrackingMouseEnteredAndExited, NSTrackingMouseMoved, NSView,
                    NSViewFrameDidChangeNotification, NSWindowDidChangeOcclusionStateNotification,
                    NSWindowStyleMaskNonactivatingPanel, NSZeroRect)
from Foundation import NSMutableIndexSet, NSNotificationCenter, NSObject, NSRunLoop, NSRunLoopCommonModes, NSTimer

from agent_command_tab.agent_adapters import (list_agent_tool_names_whose_conversations_can_be_resumed,
                                              list_agent_tool_names_whose_sessions_can_talk_to_each_other,
                                              list_slash_commands_of_the_built_in_agent_tools)
from agent_command_tab.agent_adapters.base import COMMAND_THAT_STARTS_A_NEW_CONVERSATION
from agent_command_tab.conversation_search_texts import text_contains
from agent_command_tab.dashboard_core_api import ActionRequest
from agent_command_tab.list_sorting import sort_agent_session_entries, sort_window_entries
from agent_command_tab.messages_between_agent_sessions import explain_why_sessions_of_agent_tool_cant_take_messages
from agent_command_tab.session_status_computation import (STATES_OF_AN_AGENT_THAT_TAKES_TEXT_AT_ITS_PROMPT,
                                                          split_agent_sessions_into_pausable_and_resumable)
from agent_command_tab.settings_store import DEFAULT_SETTINGS
from agent_command_tab.snapshot_data_classes import (build_window_title_shown_in_the_list, iterate_agent_session_entries,
                                                     rename_window_entry, replace_title_in_snapshot)
from agent_command_tab.user_interface.agent_tool_icons import build_agent_tool_icons, build_text_image, describe_agent_tool_icon
from agent_command_tab.user_interface.control_helpers import (add_menu_item_that_sends_action_to_target,
                                                              is_a_command_press_of_letter, show_symbol_on_button)
from agent_command_tab.user_interface.named_colors import appearance_is_dark, build_color_from_name, choose_list_background_color
from agent_command_tab.user_interface.pointing_hand_button import PointingHandButton
from agent_command_tab.user_interface.process_and_session_info_alerts import shorten_command_for_alert
from agent_command_tab.user_interface.row_text_rendering import (DOT_GLYPH_AND_COLOR_BY_STATE,
                                                                 LONGEST_TEXT_BY_COLUMN_FIELD_NAME, RowTextParts,
                                                                 build_agent_session_row_text_parts,
                                                                 build_child_process_row_text_parts,
                                                                 build_dot_text, build_monitor_row_text_parts,
                                                                 build_tree_connector_text,
                                                                 build_window_row_text_parts, format_elapsed_time)
from agent_command_tab.user_interface.search_box_search import SearchBoxSearch
from agent_command_tab.user_interface.talk_to_each_other_alert import list_tab_titles_for_alert
from agent_command_tab.voice_notifications import menu_item_turns_voice_notifications_on, session_has_voice_notifications

ROW_HEIGHT = 20
FONT_SIZE = 12
ROW_ICON_BUTTON_SIZE = 16  # the "+" row's button
NEW_WINDOW_BUTTON_TOOL_TIP = "Start an agent session in a new window"  # the "+" row's button, whose click opens a menu of the agent tools
# Each row's arrow (closed ›, open ⌄) opens or closes just that row;
# every row keeps the arrow's room, so names line up whether or not a row has one.
DISCLOSURE_ARROW_SLOT_WIDTH = 14
DISCLOSURE_ARROW_POINT_SIZE = 9
DISCLOSURE_ARROW_LOOKS = {False: ("chevron.right", ">", "Open"), True: ("chevron.down", "v", "Close")}  # by whether the row is open
ROW_LEFT_MARGIN = 8
GAP_AFTER_PREFIX = 2
NAME_FIELD_PADDING = 4
GAP_BEFORE_DETAILS = 8
# Between the columns at a tab row's right edge, so a column's text and the next column's text
# have room between them.
GAP_BETWEEN_COLUMNS = 16
ROW_RIGHT_MARGIN = 8
TEXT_FIELD_INSETS = 5  # a label's text sits a few points inside its field
# A collapsed window's state counts can grow ("9 idle" becomes "10 idle") without widening the dropdown.
ROOM_FOR_GROWING_DETAILS = "0000"
DIM_DOT_ALPHA = 0.25  # a working dot's opacity in the dim half of its blink
# The opacity of a tab row the search shows only because its conversation holds the text, not its title or its window's.
CONVERSATION_ONLY_MATCH_ROW_ALPHA = 0.5
# How many measured text widths a list keeps (measure_text_width) before it starts over.
LARGEST_NUMBER_OF_KEPT_TEXT_WIDTHS = 5000
SECONDS_TO_HOLD_BEFORE_PEEKING = 0.15
# How long a list waits for a window the "+" row opened to show, to select its tab row: its agent
# starts within seconds, and a launch command that fails leaves a plain shell window, which an
# agent started there by hand later mustn't move the selection to.
SECONDS_TO_WAIT_FOR_A_NEW_WINDOW_TO_SHOW = 60
# How long after the "+" row opened that window a list still selects its tab row once both show: a
# list that wasn't on screen when the window showed (the dropdown, which closes as "+" is used),
# and a row Hide Idle hid for a moment (its tab "idle" until the hooks' report of its start makes
# it "new"). Not hours later, with the selection the user left there since.
SECONDS_A_LIST_MAY_SELECT_A_NEW_WINDOW = 10 * 60
SMALLEST_TAB_NAME_WIDTH = 80  # a narrower sidebar or window drops columns (COLUMN_NAMES_IN_DROP_ORDER)
# The spare room a sidebar's or list window's column keeps beyond its widest text, and how much
# narrower that text may get before the column shrinks (choose_room_for_a_columns_texts).
SPARE_CHARACTERS_IN_A_COLUMN = 1
CHARACTERS_A_COLUMN_MAY_LOSE = 2
# A tab row's columns at its right edge, left to right: settings_store.LIST_COLUMNS, which the
# settings can show or hide, the agent tool's icon, which shows by itself when two or more
# agent tools run, and the speaker icon of a session with voice notifications on, whose column
# always shows (a click on it turns them on or off).
# Each comes with the RowTextParts field it shows (None for the two icon columns). The state is
# left-aligned in its column; the others are right-aligned. The icons and the state come first,
# right after the name, and CPU before memory.
TAB_ROW_COLUMNS = [
    ("voice_notifications_icon", None),
    ("agent_tool_icon", None),
    ("state", "state_text"),
    ("context_tokens", "context_text"),
    ("created_time", "created_time_text"),
    ("existence_duration", "existence_duration_text"),
    ("time_since_last_message", "time_since_last_message_text"),
    ("cpu_usage", "cpu_text"),
    ("memory_usage", "memory_text"),
]
LEFT_ALIGNED_COLUMN_NAMES = {"state"}
# The names shown over the columns, in a row between the top bar and the list, with "Name" at the
# left. The icon columns have none.
COLUMN_TITLES = {
    "context_tokens": "Tokens", "created_time": "Created", "existence_duration": "Age",
    "time_since_last_message": "Last Msg",
    "memory_usage": "Memory", "cpu_usage": "CPU", "voice_notifications_icon": "", "agent_tool_icon": "", "state": "Status",
}
# The speaker icon of a tab row whose session has voice notifications on; a row with them off shows none.
VOICE_NOTIFICATIONS_ICON_SYMBOL_NAME = "speaker.wave.2.fill"
VOICE_NOTIFICATIONS_ICON_FALLBACK_TEXT = "🔊"  # before macOS 11, which has no SF Symbols
VOICE_NOTIFICATIONS_ICON_POINT_SIZE = 10
# The speaker icon's color (sRGB red, green, blue) at so many seconds after its session's voice
# notification, between which it changes gradually: bright yellow, then orange, then red, then
# back to the gray it rests in (choose_speaker_icon_color), over a minute.
SPEAKER_ICON_COLOR_STOPS = [(0.0, (1.0, 0.92, 0.0)), (20.0, (1.0, 0.58, 0.0)), (40.0, (1.0, 0.23, 0.19)),
                            (60.0, (0.56, 0.56, 0.58))]
# In light mode the yellow is a deeper one, which shows on the list's very light gray, where the
# bright yellow barely does.
LIGHT_MODE_SPEAKER_ICON_COLOR_STOPS = [(0.0, (0.93, 0.68, 0.0))] + SPEAKER_ICON_COLOR_STOPS[1:]
# The hover text of a tab row's speaker icon column, by whether its session has voice notifications on.
VOICE_NOTIFICATIONS_ICON_TOOL_TIPS = {
    True: "Voice notifications are on: this session says out loud when it asks a question or finishes, "
          "while its tab isn't the one in front. Click to turn them off",
    False: "Voice notifications are off for this session. Click to turn them on"}
# What Enable voice notifications and Disable voice notifications do, in their menu items' hover text.
VOICE_NOTIFICATIONS_MENU_ITEM_TOOL_TIPS = {
    True: "Has the session say out loud when it asks a question or finishes, while its tab isn't the one in front "
          "(Settings > Voice notifications then gives them to selected sessions)",
    False: "Stops the session from saying out loud when it asks a question or finishes "
           "(Settings > Voice notifications then gives them to selected sessions)"}
NAME_COLUMN_TITLE = "Name"
NAME_COLUMN_DESCRIPTION = "the name of the window or tab"  # in its title's hover text, as COLUMN_DESCRIPTIONS are
# What a column title's hover text says the next click on it does, in the list
# (choose_what_a_click_on_a_column_title_does) and in the Saved sessions window: sort by the
# column, then the other way, then not at all.
WHAT_A_CLICK_ON_A_COLUMN_TITLE_DOES_TOOL_TIPS = {"sort": "Click to sort the list by this column",
                                                 "reverse": "Click to reverse-sort the list by this column",
                                                 "stop": "Click to stop sorting the list by this column"}
# What each column that the settings can show or hide shows: after its title in the settings'
# Columns section, and, starting with a capital letter, in the hover text of its title over the
# list (build_column_title_tool_tip). A tab row's Status says "thinking" or "running" for a working
# agent (row_text_rendering.name_and_describe_tab_rows_state), and its memory and CPU use count
# the agent and every process below it.
COLUMN_DESCRIPTIONS = {
    "state": "agent's current status such as 'thinking', 'asking', 'done', 'idle'",
    "context_tokens": "number of tokens (and % of context window) used so far",
    "created_time": "time or date when the agent was started",
    "existence_duration": "time elapsed since the agent was started",
    "time_since_last_message": "time elapsed since the last message",
    "memory_usage": "current memory usage by an agent and any subprocesses it started",
    "cpu_usage": "current CPU usage by an agent and any subprocesses it started",
}
# The sort order (list_sorting.py) a click on a title chooses, by the title's column ("name" for
# Name). Tokens sorts by the share of the context window in use; Created and Age both sort by when the agent
# started.
LIST_SORT_ORDER_BY_TITLE_NAME = {
    "name": "alphabet", "context_tokens": "context_percent", "created_time": "created_time", "existence_duration": "created_time", "memory_usage": "memory_usage",
    "cpu_usage": "cpu_usage", "state": "activity", "time_since_last_message": "time_since_last_message",
}
# The sorted column's title ends in an arrow, as in Finder: up while its values go from the
# smallest at the top (A, the shortest time) to the largest, down while they go from the largest
# (the fullest context window, the newest start, the most urgent state). These titles' orders start smallest first.
TITLE_NAMES_WHOSE_ORDER_STARTS_ASCENDING = {"name", "existence_duration", "time_since_last_message"}
SORT_ARROWS_BY_IS_ASCENDING = {True: " ▴", False: " ▾"}  # a space before the arrow
COLUMN_TITLE_FONT_SIZE = 11
COLUMN_TITLE_LINE_HEIGHT = 14
COLUMN_TITLES_ROW_PADDING = 2  # above and below the titles
# A narrow sidebar or window drops columns in this order to keep room for names (the dot's color
# still shows the state).
COLUMN_NAMES_IN_DROP_ORDER = ["created_time", "existence_duration", "time_since_last_message", "memory_usage", "cpu_usage",
                              "context_tokens", "agent_tool_icon", "voice_notifications_icon", "state"]
SLASH_COMMANDS_IN_THE_TAB_MENU = list_slash_commands_of_the_built_in_agent_tools()
# What each of those commands does, for its menu item's tooltip.
WHAT_EACH_SLASH_COMMAND_DOES = {"/compact": "summarizes its conversation so far to free up room in its context window",
                                "/clear": "starts a new conversation"}
AGENT_TOOL_NAMES_WHOSE_SESSIONS_CAN_TALK_TO_EACH_OTHER = list_agent_tool_names_whose_sessions_can_talk_to_each_other()
AGENT_TOOL_NAMES_WHOSE_CONVERSATIONS_CAN_BE_RESUMED = list_agent_tool_names_whose_conversations_can_be_resumed()
# Not monitor rows or the "+" row; process rows only alone or with
# other process rows (outlineView_selectionIndexesForProposedSelection_).
SELECTABLE_ROW_KINDS = ("window", "tab", "process")
ESCAPE_CHARACTER = "\x1b"  # the Esc key's characters (AppKit names no constant for it)
RENAME_KEY = "r"  # alone, or with Command or Command-Shift
SEARCH_KEY = "f"  # with Command: the search box at the top of the list
SEARCH_KEY_ALONE = "/"  # the search box too, typed alone
# A letter typed this soon after another continues a name typed to select its row, as AppKit's own
# selecting by name does for about this long.
SECONDS_BETWEEN_LETTERS_OF_A_TYPED_NAME = 1.0
# The hover text of the greyed-out items in the menu of several selected rows that have all exited.
AGENTS_HAVE_ENDED_TOOL_TIP = "The agents have ended"
# "Restore sessions…" in the row menus and the menu bar icon's menu; the second while nothing is
# saved, where the row menus' item and the bottom bar's Restore button are grayed out.
RESTORE_SESSIONS_TOOL_TIP = "Opens the Saved sessions window, to continue sessions saved earlier"
NO_SESSIONS_ARE_SAVED_TOOL_TIP = "No sessions are saved"
SELECTION_OUTLINE_WIDTH = 1.5
SELECTION_OUTLINE_INSET = 1
SELECTION_OUTLINE_CORNER_RADIUS = 4
# The outline of the selected rows, in macOS's accent color (blue unless changed in System Settings
# > Appearance). Nothing else in the list is marked with a rectangle.
SELECTION_OUTLINE_COLOR_MAKER = NSColor.controlAccentColor
# The mark of the current tab (the tab in front): a short bar at the left edge of its row, inside
# a selection outline's left side and before the tree's lines, in the accent color too. Hovering
# over it says what it marks. The bottom bar's legend draws a bar and a small outlined square with
# these makers and sizes (popover_container).
CURRENT_TAB_BAR_COLOR_MAKER = NSColor.controlAccentColor
CURRENT_TAB_BAR_X = 4
CURRENT_TAB_BAR_WIDTH = 3
CURRENT_TAB_BAR_CORNER_RADIUS = 1.5
CURRENT_TAB_BAR_TOP_AND_BOTTOM_INSET = 4  # from the row's top and bottom edges
CURRENT_TAB_BAR_TOOL_TIP = "Current tab"
TAB_DRAG_TYPE = "org.agent-command-tab.tab-id"
WINDOW_DRAG_TYPE = "org.agent-command-tab.window-id"
COLUMN_IDENTIFIER = "main"


class OutlineListItem(NSObject):
    """One row's item: kind is "monitor", "window", "tab", "process" for a sub row of an open tab
    row (one per process its agent started), or "new_window" for the
    "+" row at the end of the list (it has no entry); entry is its snapshot record; key, (kind,
    item ID), finds it in the controller's records (expansion, open tab rows, items)."""

    def initWithKind_itemId_(self, kind, item_id):
        self = objc.super(OutlineListItem, self).init()
        if self is None:
            return None
        self.kind = kind
        self.item_id = item_id
        self.key = (kind, item_id)
        self.entry = None
        self.parent_item = None
        self.child_items = []
        return self


class OutlineViewWithoutDisclosureTriangles(NSOutlineView):
    """An NSOutlineView that draws no disclosure triangles of its own (each row has its own arrow
    button), that tells its delegate when the button goes down on a row and comes back up, so
    holding a tab row can show that tab for a moment, that lets its delegate handle the
    list's own keys first (handle_key_press), whose menu Control-Return opens where the
    delegate says (open_the_selected_rows_menu_from_the_keyboard), and whose background follows
    light and dark mode (choose_list_background_color)."""

    def frameOfOutlineCellAtRow_(self, row):
        return NSZeroRect

    def viewDidChangeEffectiveAppearance(self):
        objc.super(OutlineViewWithoutDisclosureTriangles, self).viewDidChangeEffectiveAppearance()
        self.setBackgroundColor_(choose_list_background_color(self.effectiveAppearance()))

    def showContextMenuForSelection_(self, sender):
        # macOS's context menu key, Control-Return from macOS 15; AppKit's own opens the menu at the row's left edge.
        if not self.delegate().open_the_selected_rows_menu_from_the_keyboard():
            objc.super(OutlineViewWithoutDisclosureTriangles, self).showContextMenuForSelection_(sender)

    def keyDown_(self, event):
        if not self.delegate().handle_key_press(event.charactersIgnoringModifiers(), event.modifierFlags()):
            objc.super(OutlineViewWithoutDisclosureTriangles, self).keyDown_(event)

    def mouseDown_(self, event):
        if (not event.modifierFlags() & NSEventModifierFlagControl
                and self.delegate().change_voice_notifications_of_the_row_under_a_click(event)):
            # A click on a row's speaker icon column, which neither selects the row nor shows its tab,
            # also as the second click of a quick pair (that would otherwise be a double-click).
            return
        is_plain_press = event.clickCount() == 1 and not event.modifierFlags() & NSEventModifierFlagControl
        if is_plain_press:
            self.delegate().row_pressed(self.rowAtPoint_(self.convertPoint_fromView_(event.locationInWindow(), None)))
        try:
            objc.super(OutlineViewWithoutDisclosureTriangles, self).mouseDown_(event)  # returns once the button is up
        finally:
            if is_plain_press:  # always, or the list would hold back every snapshot from then on
                self.delegate().row_released()


def compute_selection_outline_rect(row_bounds, is_flipped, joins_the_row_above, joins_the_row_below):
    """Returns the NSRect of the rounded rectangle a selected row strokes: its bounds
    inset by SELECTION_OUTLINE_INSET, run on past each edge it shares with a selected row above or
    below, so that the row's clip cuts off that edge and its corners and adjacent selected rows
    show one outline around them all.

    Args:
        row_bounds: The row view's bounds.
        is_flipped: Whether the row view's y axis points down (the row above is then at the smaller y).
        joins_the_row_above: Whether the row above is selected too.
        joins_the_row_below: Whether the row below is selected too.
    """
    (x, y), (width, height) = NSInsetRect(row_bounds, SELECTION_OUTLINE_INSET, SELECTION_OUTLINE_INSET)
    run_on = SELECTION_OUTLINE_INSET + SELECTION_OUTLINE_CORNER_RADIUS + SELECTION_OUTLINE_WIDTH
    joins_at_smaller_y, joins_at_larger_y = ((joins_the_row_above, joins_the_row_below) if is_flipped
                                             else (joins_the_row_below, joins_the_row_above))
    if joins_at_smaller_y:
        y, height = y - run_on, height + run_on
    if joins_at_larger_y:
        height += run_on
    return NSMakeRect(x, y, width, height)


class RowViewWithSelectionOutline(NSTableRowView):
    """A row that shows it is selected with an outline (SELECTION_OUTLINE_COLOR_MAKER) rather than a filled
    background, so its text keeps its colors; adjacent selected rows share one outline, which also takes in
    the process rows of a selected tab row, though
    they aren't selected."""

    def drawSelectionInRect_(self, dirty_rect):
        self.draw_selection_outline_if_inside_one()

    def drawBackgroundInRect_(self, dirty_rect):
        objc.super(RowViewWithSelectionOutline, self).drawBackgroundInRect_(dirty_rect)
        # A process row of a selected tab row draws its part of the tab row's outline.
        if not self.isSelected():
            self.draw_selection_outline_if_inside_one()

    @objc.python_method
    def find_outline_view_and_row(self):
        """Returns the list's outline view and this row's index in it, or (None, -1)."""
        outline_view = self.superview()
        while outline_view is not None and not isinstance(outline_view, NSOutlineView):
            outline_view = outline_view.superview()  # AppKit puts some rows in a clip view of its own, NSTableRowsClipView
        return outline_view, outline_view.rowForView_(self) if outline_view is not None else -1

    @objc.python_method
    def find_selection_outline_rows(self):
        """Returns whether this row, the row above it and the row below it are inside a selection
        outline (AgentSessionListController.row_is_inside_the_selection_outline). A row view that
        isn't one of the list's rows now (drawn while it is reused, say) goes by AppKit's
        selection flags."""
        outline_view, row = self.find_outline_view_and_row()
        if row < 0:
            return self.isSelected(), self.isPreviousRowSelected(), self.isNextRowSelected()
        row_is_inside_the_selection_outline = outline_view.delegate().row_is_inside_the_selection_outline
        return (row_is_inside_the_selection_outline(row), row_is_inside_the_selection_outline(row - 1),
                row_is_inside_the_selection_outline(row + 1))

    @objc.python_method
    def draw_selection_outline_if_inside_one(self):
        """Draws this row's part of a selection outline if it is inside one; returns whether it is."""
        try:
            is_inside, joins_the_row_above, joins_the_row_below = self.find_selection_outline_rows()
        except Exception:
            # AppKit ends the app on an exception raised while drawing, so it is printed instead, and
            # the row goes by AppKit's flags.
            traceback.print_exc()
            is_inside, joins_the_row_above, joins_the_row_below = self.isSelected(), self.isPreviousRowSelected(), self.isNextRowSelected()
        if is_inside:
            self.stroke_outline(SELECTION_OUTLINE_COLOR_MAKER(), joins_the_row_above, joins_the_row_below)
        return is_inside

    @objc.python_method
    def stroke_outline(self, color, joins_the_row_above, joins_the_row_below):
        """Strokes the row's outline (compute_selection_outline_rect) in this color."""
        NSGraphicsContext.saveGraphicsState()
        NSBezierPath.clipRect_(self.bounds())
        color.setStroke()
        outline = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            compute_selection_outline_rect(self.bounds(), self.isFlipped(), joins_the_row_above, joins_the_row_below),
            SELECTION_OUTLINE_CORNER_RADIUS, SELECTION_OUTLINE_CORNER_RADIUS)
        outline.setLineWidth_(SELECTION_OUTLINE_WIDTH)
        outline.stroke()
        NSGraphicsContext.restoreGraphicsState()

    def interiorBackgroundStyle(self):
        return NSBackgroundStyleNormal  # the row's labels keep the colors of an unselected row


def describe_session_count(count):
    """Returns "1 session" or "3 sessions", for menu item titles, which are in sentence case."""
    return f"{count} session{'' if count == 1 else 's'}"


def list_agent_sessions_that_can_be_saved(agent_session_entries):
    """Returns those of the agent sessions a Save saves (a row menu's "Save session" and the
    bottom bar's Save button): the ones whose agent runs a tool that can resume a conversation."""
    return [entry for entry in agent_session_entries if entry.status != "exited"
            and entry.agent_tool_name in AGENT_TOOL_NAMES_WHOSE_CONVERSATIONS_CAN_BE_RESUMED]


def explain_which_agent_sessions_cant_be_saved(agent_session_entries, sessions_to_save):
    """Returns what a Save's tooltip says about those of the agent sessions it doesn't save
    (sessions_to_save are those it does: list_agent_sessions_that_can_be_saved): why it saves
    none, where it is grayed out, or that it saves only some and why; "" when it saves them all."""
    tool_names = sorted(AGENT_TOOL_NAMES_WHOSE_CONVERSATIONS_CAN_BE_RESUMED)
    tools_that_can_be_saved = f"{', '.join(tool_names[:-1])} and {tool_names[-1]}"  # "Claude Code, Codex and agy"
    if not sessions_to_save:
        if all(entry.status == "exited" for entry in agent_session_entries):
            return "The agent has ended" if len(agent_session_entries) == 1 else AGENTS_HAVE_ENDED_TOOL_TIP
        return f"Only {tools_that_can_be_saved} sessions can be saved"
    if len(sessions_to_save) < len(agent_session_entries):
        return (f"Saves {len(sessions_to_save)} of the {len(agent_session_entries)} sessions: only "
                f"{tools_that_can_be_saved} sessions whose agent runs can be saved")
    return ""


def list_agent_sessions_that_take_slash_command(agent_session_entries, command):
    """Returns the agent sessions whose tool takes a slash command, whatever they are doing but
    paused (the menu of several selected rows): one in the middle of a
    turn gets it when the turn ends (handle_send_slash_command_to_agent_sessions), while the core
    can't type into a suspended agent."""
    return [entry for entry in agent_session_entries if command in entry.slash_commands and entry.status != "paused"]


def explain_why_slash_command_cant_be_typed(command, agent_tool_names):
    """Returns a slash command's tooltip where these agent tools don't take it. It names the
    command, since a tool can take one and not another (agy takes /compact, not /clear)."""
    return f"AgentCommandTab can't type {command} into {' or '.join(agent_tool_names)}"


ListSearch = collections.namedtuple("ListSearch", ["text", "is_case_sensitive", "session_ids_whose_conversations_match"])
ListSearch.__doc__ = ("A search the list's rows show: the search box's text (matched as one phrase), whether "
                      "case counts (the \"aA\" checkbox), and the agent sessions whose conversations hold it, as the core "
                      "found them (DashboardCore.handle_find_agent_sessions_whose_conversations_contain).")


def tab_title_matches_the_search(agent_session_entry, list_search):
    """Whether the tab's title holds the search box's text."""
    title = agent_session_entry.tab_title
    return text_contains(title, title.casefold(), list_search.text, list_search.is_case_sensitive)


def window_title_matches_the_search(window_entry, list_search):
    """Whether the window row's title, as the list shows it (build_window_title_shown_in_the_list:
    "tmux: research", "planning (2)"), holds the search box's text."""
    title = build_window_title_shown_in_the_list(window_entry)
    return text_contains(title, title.casefold(), list_search.text, list_search.is_case_sensitive)


def tab_row_matches_only_by_its_conversation(agent_session_entry, window_entry, list_search):
    """Whether a search shows the tab's row only because its conversation holds the text, not its
    title or its window's: the row is dimmed."""
    return (bool(list_search.text) and not tab_title_matches_the_search(agent_session_entry, list_search)
            and not window_title_matches_the_search(window_entry, list_search)
            and agent_session_entry.session_id in list_search.session_ids_whose_conversations_match)


def tab_row_is_hidden(agent_session_entry, idle_tabs_are_hidden, list_search=None):
    """Whether the list hides the agent session's tab row, whatever its window's title: while the
    search box holds text, a row whose title holds it and a row whose conversation does show,
    whether or not Hide Idle is on; otherwise "Hide Idle" hides idle tabs' rows. It only
    hides rows: a window row still stands for its whole iTerm2 window, so the window's menu and
    the top bar's buttons act on its hidden agent sessions too.

    Args:
        agent_session_entry: The tab's AgentSessionEntry.
        idle_tabs_are_hidden: Whether Hide Idle is on.
        list_search: The ListSearch the rows show, or None.
    """
    if list_search is not None and list_search.text:
        return not (tab_title_matches_the_search(agent_session_entry, list_search)
                    or agent_session_entry.session_id in list_search.session_ids_whose_conversations_match)
    return idle_tabs_are_hidden and agent_session_entry.status == "idle"


def list_agent_sessions_whose_tab_rows_show(window_entry, idle_tabs_are_hidden, list_search=None):
    """Returns the window's agent sessions whose tab rows the list shows: during a search, all of
    them when the window's title holds the text (window_title_matches_the_search), as a found
    folder shows what it holds; otherwise those tab_row_is_hidden doesn't hide."""
    if list_search is not None and list_search.text and window_title_matches_the_search(window_entry, list_search):
        return list(window_entry.agent_sessions)
    return [entry for entry in window_entry.agent_sessions if not tab_row_is_hidden(entry, idle_tabs_are_hidden, list_search)]


def window_row_is_hidden(window_entry, idle_tabs_are_hidden, list_search=None):
    """Whether the list hides a window row: it has agent sessions, and none of their tab rows shows
    (list_agent_sessions_whose_tab_rows_show)."""
    return bool(window_entry.agent_sessions) and not list_agent_sessions_whose_tab_rows_show(
        window_entry, idle_tabs_are_hidden, list_search)


def list_window_and_tab_item_keys(snapshot):
    """Returns the item keys of every window and agent session tab in the snapshot, also those
    whose rows Hide Idle hides, so a hidden window keeps its collapsed state and a hidden tab
    whether it is open for when its row shows again."""
    return ({("window", window_entry.window_id) for monitor_entry in snapshot.monitors for window_entry in monitor_entry.windows}
            | {("tab", entry.tab_id) for _, _, entry in iterate_agent_session_entries(snapshot)})


def snapshot_shows_monitor_rows(snapshot):
    """Whether the list groups windows under monitor rows: only with two or more monitors."""
    return len(snapshot.monitors) > 1


def list_sessions_and_processes_of_process_rows(process_items):
    """Returns [(session ID, ChildProcessEntry)] for process rows' items, read at once: a snapshot
    applied while a menu or an alert is open takes a row whose process ended away from its tab
    row."""
    return [(process_item.parent_item.entry.session_id, process_item.entry) for process_item in process_items]


def list_moves_that_reorder(items_before, items_after):
    """Returns the (from index, to index) moves that, made one after another, turn items_before
    into items_after, the same items in another order: each move takes the item at the first index
    out and puts it back at the second, as NSOutlineView's moveItemAtIndex:inParent:toIndex:inParent: does."""
    items = list(items_before)
    moves = []
    for target_index, item in enumerate(items_after):
        current_index = items.index(item)
        if current_index != target_index:
            moves.append((current_index, target_index))
            items.insert(target_index, items.pop(current_index))
    return moves


def find_item_id_to_drop_before(sibling_items, dragged_item, child_index):
    """Returns (whether a row dropped at child_index among sibling_items, the rows of its new
    parent, lands back where it was, the item ID of the row it then goes before or None to go
    last). The dragged row is among sibling_items when it stays in the same parent."""
    # Dropped just after or just before itself (a child_index of -1, a drop on the parent's own row, is neither).
    if dragged_item in sibling_items[max(child_index - 1, 0):max(child_index + 1, 0)]:
        return True, None
    return False, sibling_items[child_index].item_id if 0 <= child_index < len(sibling_items) else None


def build_index_set(indexes):
    """Returns an NSIndexSet holding the given row indexes."""
    index_set = NSMutableIndexSet.alloc().init()
    for index in indexes:
        index_set.addIndex_(index)
    return index_set


def run_without_animation(change_rows):
    """Calls change_rows (expanding, collapsing or resizing rows) with the outline view's slide
    animation off, so the rows change at once; the animation setting is restored even if it raises."""
    NSAnimationContext.beginGrouping()
    NSAnimationContext.currentContext().setDuration_(0)
    try:
        change_rows()
    finally:
        NSAnimationContext.endGrouping()


def make_label_text_field():
    """Returns a borderless, non-editable, single-line text field."""
    text_field = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 10, ROW_HEIGHT))
    text_field.setBezeled_(False)
    text_field.setDrawsBackground_(False)
    text_field.setEditable_(False)
    text_field.setSelectable_(False)
    text_field.cell().setLineBreakMode_(NSLineBreakByTruncatingTail)
    text_field.cell().setUsesSingleLineMode_(True)
    return text_field


def make_one_line_wrapping_label_text_field():
    """Returns a label like make_label_text_field's, but a wrapping one of at most one line, ending
    in "…" when the text doesn't fit: in the same fixed line height, its text sits 2 points higher
    than a single-line field's."""
    text_field = make_label_text_field()
    text_field.cell().setUsesSingleLineMode_(False)
    text_field.cell().setWraps_(True)
    text_field.cell().setLineBreakMode_(NSLineBreakByWordWrapping)
    text_field.cell().setTruncatesLastVisibleLine_(True)
    text_field.setMaximumNumberOfLines_(1)
    return text_field


class RowButton(PointingHandButton):
    """A button inside a row, with the pointing hand. While it is pressed, its target (the list
    controller) holds snapshots, as a press on the row itself does, so a snapshot can't reorder
    or reload the rows under it and leave its click without a row."""

    def mouseDown_(self, event):
        list_controller = self.target()
        # A double-click that starts here isn't the row's: its second click must not show the row
        # an earlier single click hit.
        list_controller.item_under_first_click = None
        list_controller.row_pressed(-1)  # held as a press on a row is, without peeking (no row)
        try:
            objc.super(RowButton, self).mouseDown_(event)  # returns once the button is up, after the action
        finally:
            list_controller.row_released()


def choose_speaker_icon_color(seconds_since_the_voice_notification, is_dark_mode):
    """Returns the speaker icon's color, (red, green, blue) in sRGB from 0 to 1, so many seconds
    after its session's last voice notification (None for none): along SPEAKER_ICON_COLOR_STOPS
    (LIGHT_MODE_SPEAKER_ICON_COLOR_STOPS in light mode), changing evenly between two stops, and the
    resting gray, the last stop, before the first and after the last."""
    color_stops = SPEAKER_ICON_COLOR_STOPS if is_dark_mode else LIGHT_MODE_SPEAKER_ICON_COLOR_STOPS
    if seconds_since_the_voice_notification is None or seconds_since_the_voice_notification < 0:
        return color_stops[-1][1]
    for (start_seconds, start_color), (end_seconds, end_color) in zip(color_stops, color_stops[1:]):
        if seconds_since_the_voice_notification < end_seconds:
            share_of_the_way = (seconds_since_the_voice_notification - start_seconds) / (end_seconds - start_seconds)
            return tuple(start + (end - start) * share_of_the_way for start, end in zip(start_color, end_color))
    return color_stops[-1][1]


def make_row_icon_image_view():
    """Returns the view of an icon column of a row (TAB_ROW_COLUMNS), which shows its icon at its own size."""
    icon_image_view = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, 10, ROW_HEIGHT))
    icon_image_view.setImageScaling_(NSImageScaleNone)
    return icon_image_view


def build_voice_notifications_icon(fallback_font):
    """Returns the speaker icon of a tab row whose session has voice notifications on
    (VOICE_NOTIFICATIONS_ICON_SYMBOL_NAME), or, where that symbol doesn't exist, its fallback text
    drawn in fallback_font."""
    image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(VOICE_NOTIFICATIONS_ICON_SYMBOL_NAME,
                                                                        "Voice notifications on")
    if image is None:
        return build_text_image(VOICE_NOTIFICATIONS_ICON_FALLBACK_TEXT, fallback_font)
    return image.imageWithSymbolConfiguration_(NSImageSymbolConfiguration.configurationWithPointSize_weight_(
        VOICE_NOTIFICATIONS_ICON_POINT_SIZE, NSFontWeightRegular))


def make_row_icon_button():
    """Returns a small borderless gray button for a row, without a tooltip (a row's arrow says what
    it does; the "+" row's button gets NEW_WINDOW_BUTTON_TOOL_TIP); show_symbol_on_button gives it
    its icon."""
    button = RowButton.alloc().initWithFrame_(NSMakeRect(0, 0, ROW_ICON_BUTTON_SIZE, ROW_ICON_BUTTON_SIZE))
    button.setBordered_(False)
    button.setImagePosition_(NSImageOnly)
    button.setContentTintColor_(NSColor.secondaryLabelColor())
    return button


def choose_room_for_a_columns_texts(widest_text_width, room_before, character_width):
    """Returns the room a column keeps for its texts in the sidebar and the list window, whose width
    the user sets: the widest text and SPARE_CHARACTERS_IN_A_COLUMN more,
    kept as it was while the widest text still fits and is at most CHARACTERS_A_COLUMN_MAY_LOSE
    narrower than when it was set, so a number gaining or losing a digit (9 to 10, and back)
    doesn't move the columns, while a wider text widens its column at once.

    Args:
        widest_text_width: The widest of the column's texts now, in points (0 for none).
        room_before: What this returned last time, or 0.
        character_width: One character's width in the rows' monospaced font.
    """
    if not widest_text_width:
        return 0
    rounding_slack = 0.5  # text widths are sums of character widths, give or take a fraction of a point
    if widest_text_width - rounding_slack <= room_before <= (
            widest_text_width + (SPARE_CHARACTERS_IN_A_COLUMN + CHARACTERS_A_COLUMN_MAY_LOSE) * character_width + rounding_slack):
        return room_before
    return widest_text_width + SPARE_CHARACTERS_IN_A_COLUMN * character_width


def place_columns_from_the_right(right_edge, column_widths):
    """Returns {column name: (x, width)} for the TAB_ROW_COLUMNS with a width (a hidden column's
    is 0), placed right to left from right_edge with GAP_BETWEEN_COLUMNS between them: where a tab
    row shows them, and the row of column titles their titles."""
    placed_columns = {}
    for column_name, _ in reversed(TAB_ROW_COLUMNS):
        if column_widths[column_name] > 0:
            right_edge -= column_widths[column_name]
            placed_columns[column_name] = (right_edge, column_widths[column_name])
            right_edge -= GAP_BETWEEN_COLUMNS
    return placed_columns


def choose_what_a_click_on_a_column_title_does(title_name, list_sort_order, list_sort_order_is_reversed):
    """Returns (the sort order a click on this title chooses, whether in its other direction, the
    sentence of the title's hover text that says so). A click at a time sorts by the title's
    column in its first direction, then the other, then goes back to the manual order.

    Args:
        title_name: "name", or the column's name: a key of LIST_SORT_ORDER_BY_TITLE_NAME.
        list_sort_order: The order the list is sorted in now (one of list_sorting.LIST_SORT_ORDERS).
        list_sort_order_is_reversed: Whether it is sorted in that order's other direction.
    """
    sort_order_of_the_title = LIST_SORT_ORDER_BY_TITLE_NAME[title_name]
    if sort_order_of_the_title != list_sort_order:
        return sort_order_of_the_title, False, WHAT_A_CLICK_ON_A_COLUMN_TITLE_DOES_TOOL_TIPS["sort"]
    if not list_sort_order_is_reversed:
        return sort_order_of_the_title, True, WHAT_A_CLICK_ON_A_COLUMN_TITLE_DOES_TOOL_TIPS["reverse"]
    return "manual", False, WHAT_A_CLICK_ON_A_COLUMN_TITLE_DOES_TOOL_TIPS["stop"]


def build_column_title_tool_tip(title_name, list_sort_order, list_sort_order_is_reversed):
    """Returns the hover text of a column title that sorts: what its column shows
    (COLUMN_DESCRIPTIONS, or NAME_COLUMN_DESCRIPTION for "Name"), then what a click on it does now,
    such as "Time elapsed since the last message. Click to sort the list by this column".

    Args:
        title_name, list_sort_order, list_sort_order_is_reversed: See choose_what_a_click_on_a_column_title_does.
    """
    _, _, what_a_click_does = choose_what_a_click_on_a_column_title_does(title_name, list_sort_order, list_sort_order_is_reversed)
    description = NAME_COLUMN_DESCRIPTION if title_name == "name" else COLUMN_DESCRIPTIONS[title_name]
    return f"{description[0].upper()}{description[1:]}. {what_a_click_does}"


class ColumnTitlesRowView(NSView):
    """The row of column titles between the top bar and the list:
    "Name" centered over the names, and each shown column's title over it, aligned as its texts are, with its
    last line just above the first row. The list controller fills it and sets the columns' widths;
    the columns are placed as a tab row places them, from the outline view's right edge, which is
    left of this row's while the list shows a scroller that takes room. A click on a title, or
    anywhere above its column, reports the title's name ("name", or the column's) to
    on_title_clicked, which sorts the list. The pointer is the pointing hand where a click sorts,
    set as PointingHandButton sets it: from a cursor rect in the
    dropdown and the list window, and from a tracking area in the sidebar, which turns cursor
    rects off."""

    def initWithOutlineView_(self, outline_view):
        self = objc.super(ColumnTitlesRowView, self).initWithFrame_(NSMakeRect(0, 0, 400, 0))
        if self is None:
            return None
        self.addTrackingArea_(NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            NSZeroRect, NSTrackingMouseEnteredAndExited | NSTrackingMouseMoved | NSTrackingCursorUpdate
            | NSTrackingActiveAlways | NSTrackingInVisibleRect, self, None))
        self.outline_view = outline_view
        # Every title is the same kind of field, so they all stand on one line.
        self.name_title_text_field = make_one_line_wrapping_label_text_field()
        self.column_title_text_fields = {column_name: make_one_line_wrapping_label_text_field() for column_name, _ in TAB_ROW_COLUMNS}
        for subview in (self.name_title_text_field, *self.column_title_text_fields.values()):
            self.addSubview_(subview)
        self.column_widths = {column_name: 0 for column_name, _ in TAB_ROW_COLUMNS}  # set by the list controller
        self.laid_out_for_list_width = None  # the list's width at the last layout
        self.on_title_clicked = lambda title_name: None  # set by the list controller
        self.title_name_under_press = None
        return self

    def acceptsFirstMouse_(self, event):
        return True  # the sidebar's titles sort from the first click, though the dashboard isn't the active app

    def hitTest_(self, point):
        # The row takes the clicks on its titles itself, rather than the labels.
        return self if objc.super(ColumnTitlesRowView, self).hitTest_(point) is not None else None

    def mouseDown_(self, event):
        self.title_name_under_press = self.find_title_name_at(self.convertPoint_fromView_(event.locationInWindow(), None))

    def mouseUp_(self, event):
        """Reports a click: the button went down and came up above the same title."""
        title_name = self.find_title_name_at(self.convertPoint_fromView_(event.locationInWindow(), None))
        if title_name is not None and title_name == self.title_name_under_press:
            self.on_title_clicked(title_name)
        self.title_name_under_press = None

    @objc.python_method
    def list_titles_that_sort(self):
        """Returns [(title name, its label's frame)] for the shown titles that sort."""
        return [(title_name, text_field.frame())
                for title_name, text_field in [("name", self.name_title_text_field), *self.column_title_text_fields.items()]
                if title_name in LIST_SORT_ORDER_BY_TITLE_NAME and not text_field.isHidden()]

    @objc.python_method
    def find_title_name_at(self, point):
        """Returns the name ("name", or the column's) of the shown title that sorts and whose
        column holds point's x, or None; None also for a point outside the row, so a press on a
        title that comes up above or below the row is no click on it."""
        if not NSMouseInRect(point, self.bounds(), self.isFlipped()):
            return None
        for title_name, frame in self.list_titles_that_sort():
            if frame.origin.x <= point.x < frame.origin.x + frame.size.width:
                return title_name
        return None

    def resetCursorRects(self):
        if not self.isHiddenOrHasHiddenAncestor():
            for _, frame in self.list_titles_that_sort():
                self.addCursorRect_cursor_(NSMakeRect(frame.origin.x, 0, frame.size.width, self.bounds().size.height),
                                           NSCursor.pointingHandCursor())

    @objc.python_method
    def show_the_pointer_at(self, point):
        """Shows the pointing hand above a title that sorts, and the arrow elsewhere in the row."""
        if not self.isHiddenOrHasHiddenAncestor() and self.find_title_name_at(point) is not None:
            NSCursor.pointingHandCursor().set()
        else:
            NSCursor.arrowCursor().set()

    def cursorUpdate_(self, event):
        self.show_the_pointer_at(self.convertPoint_fromView_(self.window().mouseLocationOutsideOfEventStream(), None))

    def mouseEntered_(self, event):
        self.show_the_pointer_at(self.convertPoint_fromView_(event.locationInWindow(), None))

    def mouseMoved_(self, event):
        self.show_the_pointer_at(self.convertPoint_fromView_(event.locationInWindow(), None))

    def mouseExited_(self, event):
        NSCursor.arrowCursor().set()

    def layout(self):
        objc.super(ColumnTitlesRowView, self).layout()
        self.laid_out_for_list_width = self.outline_view.frame().size.width
        placed_columns = place_columns_from_the_right(self.laid_out_for_list_width - ROW_RIGHT_MARGIN, self.column_widths)
        # "Name" is centered over the room the rows' names have, up to the columns.
        names_right_edge = min((column_x for column_x, _ in placed_columns.values()), default=ROW_LEFT_MARGIN) - GAP_BEFORE_DETAILS
        name_title_size = self.name_title_text_field.fittingSize()
        self.name_title_text_field.setFrame_(NSMakeRect(ROW_LEFT_MARGIN, COLUMN_TITLES_ROW_PADDING,
                                                        max(names_right_edge - ROW_LEFT_MARGIN, name_title_size.width),
                                                        name_title_size.height))
        for column_name, text_field in self.column_title_text_fields.items():
            text_field.setHidden_(column_name not in placed_columns)
            if column_name in placed_columns:
                column_x, column_width = placed_columns[column_name]
                text_field.setFrame_(NSMakeRect(column_x, COLUMN_TITLES_ROW_PADDING, column_width, text_field.fittingSize().height))
        if self.window() is not None:
            self.window().invalidateCursorRectsForView_(self)  # the hand's areas follow the titles


class CurrentTabBarView(NSView):
    """The mark of the current tab: a short bar (CURRENT_TAB_BAR_COLOR_MAKER) CURRENT_TAB_BAR_X from
    the left edge of its row, as tall as this view, which is as wide as the row's left margin.
    A click goes through it to the row."""

    def hitTest_(self, point):
        return None

    def drawRect_(self, rect):
        CURRENT_TAB_BAR_COLOR_MAKER().setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(CURRENT_TAB_BAR_X, 0, CURRENT_TAB_BAR_WIDTH, self.bounds().size.height),
            CURRENT_TAB_BAR_CORNER_RADIUS, CURRENT_TAB_BAR_CORNER_RADIUS).fill()


class AgentListRowView(NSTableCellView):
    """A row: [tree connector] [arrow] [dot] [name] [details] ... then, on a tab row and a
    process row, the TAB_ROW_COLUMNS at the right edge. The arrow opens or closes the row (a
    monitor's or window's rows below it, a tab's process rows); rows without one keep its room. The list
    controller sets each column's width, 0 for a hidden column, so the columns line up from row
    to row."""

    def initWithFrame_(self, frame):
        self = objc.super(AgentListRowView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.prefix_text_field = make_label_text_field()  # the tree connector
        self.disclosure_button = make_row_icon_button()
        self.dot_text_field = make_label_text_field()
        self.name_text_field = make_label_text_field()
        self.details_text_field = make_label_text_field()
        self.column_views = {column_name: make_label_text_field() if parts_field_name else make_row_icon_image_view()
                             for column_name, parts_field_name in TAB_ROW_COLUMNS}
        self.column_widths = {column_name: 0 for column_name, _ in TAB_ROW_COLUMNS}  # set by the list controller
        self.new_window_button = make_row_icon_button()  # the "+" row's only content
        show_symbol_on_button(self.new_window_button, "plus", "+", "New window with an agent session")
        self.new_window_button.setToolTip_(NEW_WINDOW_BUTTON_TOOL_TIP)
        self.current_tab_bar_view = CurrentTabBarView.alloc().initWithFrame_(NSZeroRect)  # shown on the current tab's row (fill_row_view)
        self.current_tab_bar_view.setHidden_(True)
        self.current_tab_bar_view.setToolTip_(CURRENT_TAB_BAR_TOOL_TIP)
        for subview in (self.current_tab_bar_view, self.prefix_text_field, self.disclosure_button, self.dot_text_field,
                        self.name_text_field, self.details_text_field, *self.column_views.values(), self.new_window_button):
            self.addSubview_(subview)
        self.setTextField_(self.name_text_field)
        self.shows_columns = False  # tab and process rows
        self.name_runs_over_empty_columns = False  # process rows
        self.details_are_right_aligned = False  # window rows
        self.shows_disclosure_button = False  # a row that can open or close
        self.tree_line_x = None  # set on the "+" row: its button is centered on the tree's vertical line
        self.look = None  # what the row shows, set by the list controller's fill_row_view
        return self

    def layout(self):
        objc.super(AgentListRowView, self).layout()
        bounds = self.bounds()
        # The current tab's bar has the row's left margin to itself, so the pointer finds its tooltip.
        self.current_tab_bar_view.setFrame_(NSMakeRect(
            0, CURRENT_TAB_BAR_TOP_AND_BOTTOM_INSET, ROW_LEFT_MARGIN, bounds.size.height - 2 * CURRENT_TAB_BAR_TOP_AND_BOTTOM_INSET))
        text_height = self.name_text_field.fittingSize().height
        y = (bounds.size.height - text_height) / 2
        prefix_width = self.prefix_text_field.fittingSize().width
        self.prefix_text_field.setFrame_(NSMakeRect(ROW_LEFT_MARGIN, y, prefix_width, text_height))
        arrow_x = ROW_LEFT_MARGIN + prefix_width
        self.disclosure_button.setHidden_(not self.shows_disclosure_button)
        self.disclosure_button.setFrame_(NSMakeRect(arrow_x, 0, DISCLOSURE_ARROW_SLOT_WIDTH, bounds.size.height))
        dot_x = arrow_x + DISCLOSURE_ARROW_SLOT_WIDTH
        dot_width = self.dot_text_field.fittingSize().width
        self.dot_text_field.setFrame_(NSMakeRect(dot_x, y, dot_width, text_height))
        name_x = dot_x + dot_width + GAP_AFTER_PREFIX
        text_right_limit = bounds.size.width - ROW_RIGHT_MARGIN  # where the name and details end; a window's details are right-aligned there
        self.new_window_button.setHidden_(self.tree_line_x is None)
        if self.tree_line_x is not None:
            self.new_window_button.setFrame_(NSMakeRect(self.tree_line_x - ROW_ICON_BUTTON_SIZE / 2,
                                                        (bounds.size.height - ROW_ICON_BUTTON_SIZE) / 2,
                                                        ROW_ICON_BUTTON_SIZE, ROW_ICON_BUTTON_SIZE))
        placed_columns = (place_columns_from_the_right(bounds.size.width - ROW_RIGHT_MARGIN, self.column_widths)
                          if self.shows_columns else {})
        for column_name, parts_field_name in TAB_ROW_COLUMNS:
            column_view = self.column_views[column_name]
            column_view.setHidden_(column_name not in placed_columns)
            if column_name not in placed_columns:
                continue
            column_x, column_width = placed_columns[column_name]
            if parts_field_name is None:  # the icon, centered in the row
                column_view.setFrame_(NSMakeRect(column_x, 0, column_width, bounds.size.height))
            else:
                column_view.setFrame_(NSMakeRect(column_x, y, column_width, text_height))
        # A process row's command runs on over the columns it leaves empty (Tokens, Status), up to its first one with text.
        columns_that_end_the_text = {column_name: placed_column for column_name, placed_column in placed_columns.items()
                                     if not self.name_runs_over_empty_columns or self.column_views[column_name].stringValue()}
        if columns_that_end_the_text:
            text_right_limit = min(column_x for column_x, _ in columns_that_end_the_text.values()) - GAP_BEFORE_DETAILS
        available_width = max(text_right_limit - name_x, 0)
        name_fitting_width = self.name_text_field.fittingSize().width + NAME_FIELD_PADDING
        details_fitting_width = self.details_text_field.fittingSize().width
        if self.name_text_field.isEditable():
            name_width = available_width * 0.6
        elif name_fitting_width + GAP_BEFORE_DETAILS + details_fitting_width <= available_width:
            name_width = name_fitting_width  # everything fits: never truncate the name
        else:
            name_width = min(name_fitting_width, max(available_width - GAP_BEFORE_DETAILS - details_fitting_width,
                                                     available_width * 0.6))
        self.name_text_field.setFrame_(NSMakeRect(name_x, y, name_width, text_height))
        details_x = name_x + name_width + GAP_BEFORE_DETAILS
        details_width = max(text_right_limit - details_x, 0)
        if not self.details_are_right_aligned:  # only as wide as its text, so the lights' hover text shows only over them
            details_width = min(details_fitting_width, details_width)
        self.details_text_field.setFrame_(NSMakeRect(details_x, y, details_width, text_height))


class AgentSessionListController(NSObject):
    """Data source, delegate and actions for one outline view.

    The owner (set with initWithOwner_) is a plain Python object with these methods:
        submit_action(action_request): forwards an ActionRequest to the core.
        tab_was_focused(list_controller): a tab or window was brought to the front from the list
            (a double-click, Return, or Show tab / Show window); the dropdown closes itself.
        rows_changed(list_controller): the shown rows changed outside a snapshot delivery, for
            example when the user expanded or collapsed a row (the container fits its size).
        list_agent_tool_names(): the agent tools that can be started, from the settings.
        start_agent_session_from_menu(window_id, folder, agent_tool_name): start an agent
            session in a new tab of that window, or, with window_id None, in a new window (the
            owner chooses the folder).
        confirm_closing_window(window_entry): asks the user whether to close that window;
            returns True for yes.
        ask_for_confirmation(explanation, action_name): asks "Are you sure?" before the action
            (one of settings_store.ACTIONS_THAT_ASK_FOR_CONFIRMATION), unless a remembered Yes
            lets it run; returns True for yes.
        submit_action_and_report_failure(action_request, failure_title, after_success=None,
            after_failure=None): like submit_action, and tells the user if the action failed;
            after_success(action_result) or after_failure() then runs on the main thread.
        duplicate_agent_session(tab_id, folder, agent_tool_name): opens a copy of the tab's agent
            session right after it.
        find_launch_command(agent_tool_name): the tool's launch command from the settings, or "".
        start_peek(session_id), end_peek(): a tab row is held (shown for a moment), then released.
        row_drag_began_or_ended(): a row's drag began or ended (drag_in_progress).
        list_sort_order_chosen(list_sort_order, list_sort_order_is_reversed): a column's title
            was clicked; the owner shows the order in every list (set_list_sort_order).
        ask_for_note_asking_agent_sessions_to_talk_to_each_other(agent_session_entries,
            left_out_agent_session_entries): shows the Talk to Each Other window; returns (the
            note the user may have edited, the entries chosen to get it), or None for Cancel.
        show_process_info(session_id, process_id): shows a process row's Info window.
        show_agent_session_info(agent_session_entry): shows a tab row's Session info window.
        copy_contact_info(session_id): puts on the clipboard what another agent session
            needs to send this one a message.
        save_agent_sessions(session_ids): saves these agent sessions' conversations to resume
            later (Save session; the owner keeps the saved list).
        has_saved_agent_sessions(): whether any sessions are saved (Restore sessions… is grayed
            out otherwise).
        open_saved_sessions_window(): shows the Saved sessions window.
        close_the_list_after_escape(list_controller): Esc was pressed in the list; the owner
            closes it and gives the keyboard back to the app that had it.
        find_agent_sessions_whose_conversations_contain(text, is_case_sensitive, on_answer): asks
            the core which agent sessions' conversations hold the text; on_answer(session IDs, or
            None when the core couldn't answer) then runs on the main thread.
        change_voice_notifications_of_tabs(tab_identities, turn_on): turns voice notifications on or off
            for the agent sessions in these tabs (a row's menu, or a click on its speaker icon column).
    """

    def initWithOwner_(self, owner):
        self = objc.super(AgentSessionListController, self).init()
        if self is None:
            return None
        self.owner = owner
        self.submit_action = owner.submit_action
        self.on_tab_focused = lambda: owner.tab_was_focused(self)
        self.on_rows_size_changed = lambda: owner.rows_changed(self)
        # Called after every snapshot, expansion and selection change; the panel sets it so its
        # buttons (expand or collapse all, pause or resume the selected rows) follow along.
        self.on_snapshot_expansion_or_selection_changed = lambda: None
        # Called when the row of column titles needs another height; the panel sets it so the list moves under it.
        self.on_column_titles_row_height_changed = lambda: None
        self.items_by_key = {}
        # The items of rows Hide Idle or the search hides, while their window or tab is in the snapshot: a row that
        # shows again comes back as the item the outline view knows (find_or_make_item).
        self.hidden_items_by_key = {}
        self.top_level_items = []
        self.new_window_row_item = OutlineListItem.alloc().initWithKind_itemId_("new_window", "new_window")
        self.collapsed_item_keys = set()
        # Tab rows that are open, showing their process rows: one more level that opens and closes,
        # closed at first.
        self.open_tab_item_keys = set()
        # Each item's row view and the outer row view around it, kept across reloads
        # (outlineView_viewForTableColumn_item_, outlineView_rowViewForItem_).
        self.row_views_by_item_key = {}
        self.outer_row_views_by_item_key = {}
        self.snapshot = None
        self.held_snapshot = None
        # As the core sent it: self.snapshot and the held snapshot can show a rename the core
        # hasn't confirmed yet, which a refused rename takes back (put_back_the_names_of_the_latest_snapshot).
        self.latest_snapshot_from_the_core = None
        # Set by the app for its three lists (the dropdown's, the sidebar's and the list window's):
        # one that isn't on screen then rebuilds its rows only when it appears (show_snapshot,
        # prepare_to_appear), and rows_wait_for_the_list_to_appear says it has a rebuild to do.
        self.defers_rebuilding_while_hidden = False
        self.rows_wait_for_the_list_to_appear = False
        # (window ID, when the "+" row opened it) of the window select_window_once_it_shows waits for, or None;
        # once it showed, the same in window_that_showed, until the next rebuild selects its tab row.
        self.window_waited_for = None
        self.window_that_showed = None
        self.rename_in_progress = False
        self.drag_in_progress = False
        self.dragged_item = None  # the row a drag carries, while one is under way
        self.row_press_in_progress = False  # the button is down on a row (row_pressed until row_released)
        self.menu_is_open = False
        self.blink_phase_is_dim = False
        self.peek_timer = None
        self.peek_in_progress = False
        self.item_under_first_click = None  # the row a single click hit, for a double-click's second click
        self.item_under_press = None  # the row the button last went down on: a drag moves only that row
        self.menu_target_item = None
        self.row_whose_menu_the_keyboard_opened = -1  # while Control-Return's menu is open, which has no clicked row
        self.menu_target_agent_session_entries = []  # the agent sessions of the selected rows, for their menu
        self.menu_target_processes = []  # (session ID, ChildProcessEntry) of each process a process row's menu acts on
        self.last_name_letter_typed_at = 0  # when a key last went to the outline view's selecting of a row by name
        self.applying_expansion_state = False
        self.item_whose_expansion_is_changing = None
        self.item_being_renamed = None
        self.title_before_rename = ""
        self.text_widths_by_text_and_font = {}  # measure_text_width's
        self.regular_font = NSFont.monospacedSystemFontOfSize_weight_(FONT_SIZE, NSFontWeightRegular)
        # The state dots' glyphs come from fonts other than the monospaced one and differ by a
        # fraction of a point, so each row is measured with the widest (measure_widest_row_width),
        # and a state change doesn't change the dropdown's width.
        self.widest_dot_glyph = max((dot_glyph for dot_glyph, _ in DOT_GLYPH_AND_COLOR_BY_STATE.values()),
                                    key=lambda dot_glyph: self.measure_text_width(dot_glyph, self.regular_font))
        self.bold_font = NSFont.monospacedSystemFontOfSize_weight_(FONT_SIZE, NSFontWeightBold)
        # The status text, easier to read and still lighter than the front tab's bold name. Every weight of
        # the font is as wide, so columns are measured in the regular one.
        self.semibold_font = NSFont.monospacedSystemFontOfSize_weight_(FONT_SIZE, NSFontWeightSemibold)
        self.column_title_font = NSFont.monospacedSystemFontOfSize_weight_(COLUMN_TITLE_FONT_SIZE, NSFontWeightMedium)
        # Each column's title with a sort arrow after it: a shown column is at least this wide, so
        # sorting by another column doesn't change the columns' widths.
        self.column_title_widths = {column_name: max(self.measure_text_width(COLUMN_TITLES[column_name] + sort_arrow,
                                                                             self.column_title_font)
                                                     for sort_arrow in SORT_ARROWS_BY_IS_ASCENDING.values())
                                    for column_name, _ in TAB_ROW_COLUMNS}
        self.right_aligned_paragraph_style = NSMutableParagraphStyle.alloc().init()
        self.right_aligned_paragraph_style.setAlignment_(NSTextAlignmentRight)
        self.right_aligned_paragraph_style.setLineBreakMode_(NSLineBreakByTruncatingTail)
        # Styled text overrides the field's own line breaking, so a name too long for its room (a
        # process row's command) ends in "…" rather than at the last space that fits.
        self.truncating_paragraph_style = NSMutableParagraphStyle.alloc().init()
        self.truncating_paragraph_style.setLineBreakMode_(NSLineBreakByTruncatingTail)
        self.agent_tool_icons_by_name = build_agent_tool_icons()
        # Each TAB_ROW_COLUMNS column's width, 0 while it is hidden or no row has text for it (measure_right_columns).
        self.column_widths = {column_name: 0 for column_name, _ in TAB_ROW_COLUMNS}
        # In the sidebar and the list window, the room each column keeps for its texts (choose_room_for_a_columns_texts).
        self.room_for_texts_by_column_name = {}
        self.character_width = self.measure_text_width("0", self.regular_font)
        self.list_width_at_the_last_measure = None  # the outline view's width measure_right_columns last fit the columns to
        self.width_is_set_by_the_user = False  # True for the sidebar's and the list window's lists; the dropdown fits its width to the rows
        self.list_sort_order = "manual"  # set by the Sort pop-up or a column title's click (list_sorting.py)
        self.list_sort_order_is_reversed = False
        self.idle_tabs_are_hidden = False  # set by the Hide Idle / Show Idle button
        # The search box at the top of the list (set_search_text, set_search_is_case_sensitive), and
        # the search the rows show (its shown_search, a ListSearch), which follows them once the core
        # has answered which conversations hold the text (search_box_search.SearchBoxSearch), so the
        # rows and the dropdown's size change once, from one search's results to the next.
        self.search_box_search = SearchBoxSearch(
            ListSearch,
            lambda text, is_case_sensitive, on_answer: self.owner.find_agent_sessions_whose_conversations_contain(
                text, is_case_sensitive, on_answer),
            lambda list_search: self.show_the_rows_again_after_a_filter_changed(),
            on_new_search_of_the_search_box=self.stop_a_return_in_the_search_box_from_waiting,
            on_answer_for_the_search_box_search=self.stop_a_return_in_the_search_box_from_waiting)
        # The ListSearch the rows were last built for (select_a_row_when_the_rows_were_built_for_another_search):
        # the search box's shown search, except while a held snapshot or a list that isn't on screen
        # keeps the rows of an earlier search in place.
        self.list_search_the_rows_were_built_for = self.search_box_search.shown_search
        # Whether a Return pressed in the search box found no row of its search to show while the
        # core was still answering: the selected row is shown once the rows of that search have one
        # (show_the_selected_row_once_the_rows_show_the_search_box_search).
        self.return_in_the_search_box_waits_for_its_rows = False
        # Command-F or "/" in the list; the panel sets it to put the keyboard in its search box,
        # returning whether it did.
        self.on_search_keys_pressed = lambda: False
        # Called when the list empties its search (after showing a tab from it); the panel empties its search box.
        self.on_search_text_cleared = lambda: None
        # Called when a rename has put the keyboard in a row's name field; the sidebar sets it, since
        # its window then has the keyboard without the dashboard being the active app.
        self.on_rename_took_the_keyboard = lambda: None
        self.shown_columns = list(DEFAULT_SETTINGS["shown_columns"])  # set from the settings (settings_store.LIST_COLUMNS)
        # The settings' voice_notifications and tab_identities_with_voice_notifications (set_voice_notification_settings).
        self.voice_notification_settings = {name: DEFAULT_SETTINGS[name]
                                            for name in ("voice_notifications", "tab_identities_with_voice_notifications")}
        self.voice_notifications_icon = build_voice_notifications_icon(self.regular_font)
        # When each tab's session last spoke a voice notification (note_voice_notification), for its
        # speaker icon's color (choose_speaker_icon_color); kept only while that color changes.
        self.voice_notification_times_by_tab_identity = {}
        self.outline_view = self.build_outline_view()
        self.column_titles_row_view = self.build_column_titles_row_view()
        self.fill_column_titles()
        self.refresh_timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            0.6, self, "refreshTimerFired:", None, True)
        NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self, "windowOcclusionStateChanged:", NSWindowDidChangeOcclusionStateNotification, None)
        self.outline_view.setPostsFrameChangedNotifications_(True)
        NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self, "outlineViewFrameChanged:", NSViewFrameDidChangeNotification, self.outline_view)
        return self

    # ----- building the view -----

    @objc.python_method
    def build_outline_view(self):
        outline_view = OutlineViewWithoutDisclosureTriangles.alloc().initWithFrame_(NSMakeRect(0, 0, 400, 300))
        column = NSTableColumn.alloc().initWithIdentifier_(COLUMN_IDENTIFIER)
        column.setResizingMask_(NSTableColumnAutoresizingMask)
        outline_view.addTableColumn_(column)
        outline_view.setOutlineTableColumn_(column)
        outline_view.setHeaderView_(None)
        outline_view.setIndentationPerLevel_(0)
        outline_view.setRowHeight_(ROW_HEIGHT)
        # The plain style has no inset margins or extra row spacing, so the rows take exactly
        # their measured size and the dropdown can be fitted to them.
        outline_view.setStyle_(NSTableViewStylePlain)
        outline_view.setIntercellSpacing_((0, 0))
        outline_view.setBackgroundColor_(choose_list_background_color(outline_view.effectiveAppearance()))
        # A click selects a window or tab row, Command-click adds or removes one, Shift-click a
        # range; RowViewWithSelectionOutline draws the selection.
        outline_view.setAllowsMultipleSelection_(True)
        outline_view.setSelectionHighlightStyle_(NSTableViewSelectionHighlightStyleRegular)
        # The one column follows the outline view's width; its container calls sizeLastColumnToFit once it is embedded.
        outline_view.setColumnAutoresizingStyle_(NSTableViewLastColumnOnlyAutoresizingStyle)
        outline_view.setDataSource_(self)
        outline_view.setDelegate_(self)
        outline_view.setTarget_(self)
        outline_view.setAction_("rowClicked:")
        outline_view.setDoubleAction_("rowDoubleClicked:")
        outline_view.registerForDraggedTypes_([TAB_DRAG_TYPE, WINDOW_DRAG_TYPE])
        outline_view.setDraggingSourceOperationMask_forLocal_(NSDragOperationMove, True)
        menu = NSMenu.alloc().initWithTitle_("")
        menu.setDelegate_(self)
        outline_view.setMenu_(menu)
        return outline_view

    @objc.python_method
    def build_column_titles_row_view(self):
        """Returns the row of column titles, whose clicks sort the list (column_title_clicked)."""
        row_view = ColumnTitlesRowView.alloc().initWithOutlineView_(self.outline_view)
        row_view.on_title_clicked = self.column_title_clicked
        return row_view

    @objc.python_method
    def fill_column_titles(self):
        """Puts the titles in the row of column titles, those of the columns the list is sorted by
        ending in an arrow (SORT_ARROWS_BY_IS_ASCENDING), and gives each title that sorts its hover
        text (build_column_title_tool_tip); update_column_titles_row sets the widths."""
        row_view = self.column_titles_row_view
        names_titles_alignments_and_text_fields = [("name", NAME_COLUMN_TITLE, NSTextAlignmentCenter, row_view.name_title_text_field)] + [
            (column_name, COLUMN_TITLES[column_name],
             NSTextAlignmentLeft if column_name in LEFT_ALIGNED_COLUMN_NAMES else NSTextAlignmentRight,
             row_view.column_title_text_fields[column_name]) for column_name, _ in TAB_ROW_COLUMNS]
        for title_name, title, alignment, text_field in names_titles_alignments_and_text_fields:
            if self.list_sort_order != "manual" and LIST_SORT_ORDER_BY_TITLE_NAME.get(title_name) == self.list_sort_order:
                title += SORT_ARROWS_BY_IS_ASCENDING[
                    (title_name in TITLE_NAMES_WHOSE_ORDER_STARTS_ASCENDING) != self.list_sort_order_is_reversed]
            paragraph_style = NSMutableParagraphStyle.alloc().init()
            paragraph_style.setAlignment_(alignment)
            paragraph_style.setMinimumLineHeight_(COLUMN_TITLE_LINE_HEIGHT)
            paragraph_style.setMaximumLineHeight_(COLUMN_TITLE_LINE_HEIGHT)
            text_field.setAttributedStringValue_(NSAttributedString.alloc().initWithString_attributes_(title, {
                NSFontAttributeName: self.column_title_font, NSForegroundColorAttributeName: NSColor.secondaryLabelColor(),
                NSParagraphStyleAttributeName: paragraph_style}))
            text_field.setToolTip_(build_column_title_tool_tip(title_name, self.list_sort_order, self.list_sort_order_is_reversed)
                                   if title_name in LIST_SORT_ORDER_BY_TITLE_NAME else None)
        row_view.setNeedsLayout_(True)  # the titles' sizes may have changed

    # ----- applying snapshots -----

    @objc.python_method
    def apply_snapshot(self, snapshot):
        """Takes a new snapshot from the core: keeps it as latest_snapshot_from_the_core and shows it (show_snapshot)."""
        self.latest_snapshot_from_the_core = snapshot
        self.show_snapshot(snapshot)

    @objc.python_method
    def show_snapshot(self, snapshot):
        """Shows a snapshot (held while a rename or drag is in progress, or the button is down
        on a row: a sorted list could reorder its rows under the held button). A list that defers
        rebuilding while hidden and isn't on screen (the closed dropdown, a hidden sidebar or list
        window) only keeps it: rebuilding the rows nobody sees took most of the time of a click on
        Hide Idle in the dropdown, so prepare_to_appear rebuilds them just before the list appears.
        A snapshot shown has the search asked again only when the conversation text the search
        looks through changed since the last snapshot shown or kept (its
        conversation_search_text_revision): until then the core's answer holds, and the title
        matches are found again in every snapshot's rows. A list that only kept snapshots asks
        as it appears (prepare_to_appear)."""
        if self.rename_in_progress or self.drag_in_progress or self.row_press_in_progress:
            self.held_snapshot = snapshot
            return
        conversation_search_text_changed = (
            self.snapshot is None
            or snapshot.conversation_search_text_revision != self.snapshot.conversation_search_text_revision)
        self.snapshot = snapshot
        self.note_whether_the_window_waited_for_showed()
        if self.defers_rebuilding_while_hidden and not self.list_is_on_screen():
            self.rows_wait_for_the_list_to_appear = True
            return
        if conversation_search_text_changed:
            self.search_box_search.ask_which_conversations_match()
        self.rebuild_rows_from_the_snapshot()

    @objc.python_method
    def rebuild_rows_from_the_snapshot(self):
        """Builds the items from self.snapshot, in the sort order and without the rows Hide Idle
        or the search hides, then updates the rows in place when only some came or went (update_rows_in_place),
        reloads them when their structure changed otherwise, and else redraws them. Rows built for
        another search than the last time get a row selected (select_a_row_when_the_rows_were_built_for_another_search)."""
        snapshot = self.snapshot
        list_search = self.search_box_search.shown_search
        children_before_by_parent = self.list_children_by_parent()
        self.measure_right_columns()
        show_monitor_rows = snapshot_shows_monitor_rows(snapshot)
        new_top_level_items = []
        live_keys = set()
        for monitor_entry in snapshot.monitors:
            window_items = [self.update_window_item(window_entry, live_keys, list_search)
                            for window_entry in self.list_window_entries_of_monitor_in_list_order(monitor_entry)
                            if not window_row_is_hidden(window_entry, self.idle_tabs_are_hidden, list_search)]
            if show_monitor_rows:
                monitor_item = self.find_or_make_item("monitor", monitor_entry.monitor_id, monitor_entry, live_keys)
                self.set_child_items(monitor_item, window_items)
                new_top_level_items.append(monitor_item)
            else:
                for window_item in window_items:
                    window_item.parent_item = None
                new_top_level_items.extend(window_items)
        keys_with_saved_row_state = live_keys | list_window_and_tab_item_keys(snapshot)
        for key in set(self.items_by_key) - live_keys:
            removed_item = self.items_by_key.pop(key)
            if key in keys_with_saved_row_state:  # hidden by Hide Idle or the search
                self.hidden_items_by_key[key] = removed_item
            else:
                removed_item.parent_item = None  # break the parent-child cycle so the item can be freed
                removed_item.child_items = []
        for key in set(self.hidden_items_by_key) - keys_with_saved_row_state:
            gone_item = self.hidden_items_by_key.pop(key)
            gone_item.parent_item = None
            gone_item.child_items = []
        self.collapsed_item_keys &= keys_with_saved_row_state
        self.open_tab_item_keys &= keys_with_saved_row_state
        # A row's views stay while its window or tab is in the snapshot, also while Hide Idle hides
        # it, so Show Idle puts them back rather than building new ones.
        for views_by_item_key in (self.row_views_by_item_key, self.outer_row_views_by_item_key):
            for key in set(views_by_item_key) - keys_with_saved_row_state - {self.new_window_row_item.key}:
                del views_by_item_key[key]
        self.top_level_items = new_top_level_items
        children_after_by_parent = self.list_children_by_parent()
        if children_after_by_parent == children_before_by_parent:
            self.redraw_visible_rows()
        elif not self.update_rows_in_place(children_before_by_parent, children_after_by_parent):
            self.reload_and_restore_expansion()
        # measure_right_columns updated the row of titles while the items were still the old rows':
        # once more now, since the row hides while no item is a tab's (measure_column_titles_row_height).
        self.update_column_titles_row()
        self.select_the_window_that_showed()
        self.select_a_row_when_the_rows_were_built_for_another_search(list_search)
        self.on_snapshot_expansion_or_selection_changed()  # a closed window may be gone

    @objc.python_method
    def list_window_entries_of_monitor_in_list_order(self, monitor_entry):
        """Returns a monitor's windows in the list's sort order, also those whose rows Hide Idle or
        the search hides: a window is ranked by its tabs whose rows show, so a hidden tab doesn't
        decide where its window goes."""
        return sort_window_entries(
            monitor_entry.windows, self.list_sort_order,
            list_ranked_agent_sessions=lambda window_entry: list_agent_sessions_whose_tab_rows_show(
                window_entry, self.idle_tabs_are_hidden, self.search_box_search.shown_search),
            is_reversed=self.list_sort_order_is_reversed)

    @objc.python_method
    def update_window_item(self, window_entry, live_keys, list_search):
        window_item = self.find_or_make_item("window", window_entry.window_id, window_entry, live_keys)
        tab_items = [self.find_or_make_item("tab", agent_session_entry.tab_id, agent_session_entry, live_keys)
                     for agent_session_entry in sort_agent_session_entries(
                         list_agent_sessions_whose_tab_rows_show(window_entry, self.idle_tabs_are_hidden, list_search),
                         self.list_sort_order, self.list_sort_order_is_reversed)]
        self.set_child_items(window_item, tab_items)
        for tab_item in tab_items:
            # The process rows exist only while the tab row is open, so a closed tab's commands
            # starting and ending don't change the rows (which reloads them).
            self.set_child_items(tab_item, [
                self.find_or_make_item("process", f"{tab_item.item_id}:{child_process.process_id}", child_process, live_keys)
                for child_process in tab_item.entry.child_processes] if self.tab_row_is_open(tab_item) else [])
        return window_item

    @objc.python_method
    def set_list_sort_order(self, list_sort_order, is_reversed):
        """Shows the rows in this order from now on (one of list_sorting.LIST_SORT_ORDERS), in its
        other direction when is_reversed, with an arrow after the titles of the columns it sorts by."""
        if (list_sort_order, is_reversed) == (self.list_sort_order, self.list_sort_order_is_reversed):
            return
        self.list_sort_order = list_sort_order
        self.list_sort_order_is_reversed = is_reversed
        self.fill_column_titles()
        if self.held_snapshot is None and self.snapshot is not None:
            self.show_snapshot(self.snapshot)  # (a held snapshot is sorted when it is applied)

    @objc.python_method
    def column_title_clicked(self, title_name):
        """Sorts by the clicked title's column, a click at a time: in its first direction, then
        the other, then back to the manual order (choose_what_a_click_on_a_column_title_does)."""
        list_sort_order, is_reversed, _ = choose_what_a_click_on_a_column_title_does(
            title_name, self.list_sort_order, self.list_sort_order_is_reversed)
        self.owner.list_sort_order_chosen(list_sort_order, is_reversed)

    @objc.python_method
    def set_idle_tabs_are_hidden(self, idle_tabs_are_hidden):
        """Hides or shows the idle tabs' rows from now on (the Hide Idle / Show Idle button)."""
        if idle_tabs_are_hidden == self.idle_tabs_are_hidden:
            return
        self.idle_tabs_are_hidden = idle_tabs_are_hidden
        self.show_the_rows_again_after_a_filter_changed()

    @objc.python_method
    def show_the_rows_again_after_a_filter_changed(self):
        """Rebuilds the rows after Hide Idle or the search changed which ones show."""
        if self.held_snapshot is None and self.snapshot is not None:
            self.show_snapshot(self.snapshot)  # (a held snapshot is filtered when it is applied)
            self.on_rows_size_changed()  # the dropdown fits its size to the rows again

    @objc.python_method
    def set_search_text(self, search_text):
        """Shows only the window rows whose title holds search_text, with all their tabs, the tab
        rows whose title holds it, and, dimmed, those whose conversation holds it, from now on; an
        empty text shows the rows as Hide Idle leaves them. A text is shown once the core has
        answered which conversations hold it, or after
        search_box_search.SECONDS_THE_ROWS_WAIT_FOR_THE_CONVERSATION_MATCHES with the title matches
        alone (SearchBoxSearch), so the rows and the dropdown's size change once, from the last
        text's results to this one's, rather than dropping the conversation matches in between.
        The rows are built again for a search that differs from the one they show: at once, or
        later, when a held snapshot is applied or a list that isn't on screen appears
        (show_snapshot). Whenever that is, the first tab row is selected, unless a selected row
        still shows (select_a_row_when_the_rows_were_built_for_another_search)."""
        self.search_box_search.set_text(search_text)

    @objc.python_method
    def stop_a_return_in_the_search_box_from_waiting(self):
        """Drops a Return in the search box that waits for the rows of its search: when the box's
        text or "aA" choice changes (it waited for the rows of the search the box held before),
        and once the core has answered for the search (its row is shown by now, there is none, or
        the rows of this answer can't show yet: a held snapshot, a list that isn't on screen)."""
        self.return_in_the_search_box_waits_for_its_rows = False

    @objc.python_method
    def select_a_row_when_the_rows_were_built_for_another_search(self, list_search):
        """Takes the ListSearch the rows were just built for, at the end of every rebuild. When it
        is another one than the time before, selects the first tab row found unless a selected
        row still shows, then shows the selected row if a Return in the search box waits for the
        rows of its search (show_the_selected_row_once_the_rows_show_the_search_box_search). With
        no row to show, the Return waits on: these may be the title matches alone, and the core's
        answer may still find a row (stop_a_return_in_the_search_box_from_waiting, where the wait
        ends). Rows built for a search the box no longer holds (a held snapshot applied before the
        core answered for the new text) and a list that went off screen show no row."""
        if list_search == self.list_search_the_rows_were_built_for:
            return
        self.list_search_the_rows_were_built_for = list_search
        self.select_the_first_tab_row_found_unless_a_row_is_selected()
        if (self.return_in_the_search_box_waits_for_its_rows and self.search_box_search.rows_show_the_search_box_search()
                and self.list_is_on_screen()):
            self.show_the_selected_row()  # show_item ends the wait

    @objc.python_method
    def select_the_first_tab_row_found_unless_a_row_is_selected(self):
        """While the rows show a search, selects the first tab row it shows when no selected row
        shows, so Return in the search box opens it."""
        if self.search_box_search.shown_search.text and not self.list_selected_items():
            first_tab_item = next((item for item in self.list_all_items() if item.kind == "tab"), None)
            if first_tab_item is not None:
                self.select_row_alone_and_scroll_to_it(first_tab_item)

    @objc.python_method
    def set_search_is_case_sensitive(self, search_is_case_sensitive):
        """Has the search count case from now on, or not (the "aA" checkbox), shown as a new text is
        (set_search_text)."""
        self.search_box_search.set_is_case_sensitive(search_is_case_sensitive)

    @objc.python_method
    def clear_the_search(self):
        """Empties the search, and the panel's search box with it."""
        self.set_search_text("")
        self.on_search_text_cleared()

    @objc.python_method
    def set_shown_columns(self, shown_columns):
        """Shows these information columns on tab rows from now on (names from settings_store.LIST_COLUMNS)."""
        if list(shown_columns) == self.shown_columns:
            return
        self.shown_columns = list(shown_columns)
        self.measure_right_columns()
        self.redraw_visible_rows()  # each row's look includes the column widths
        self.on_rows_size_changed()  # the dropdown fits its width again

    @objc.python_method
    def set_voice_notification_settings(self, voice_notifications, tab_identities_with_voice_notifications):
        """Shows the settings' voice notifications from now on: the speaker icon on the rows of the
        tabs that have them (every tab's with "all_sessions", none with "off")."""
        voice_notification_settings = {"voice_notifications": voice_notifications,
                                       "tab_identities_with_voice_notifications": list(tab_identities_with_voice_notifications)}
        if voice_notification_settings == self.voice_notification_settings:
            return
        self.voice_notification_settings = voice_notification_settings
        self.redraw_visible_rows()

    @objc.python_method
    def note_voice_notification(self, tab_identity, spoken_at):
        """Has the speaker icon of the tab's row (AgentSessionEntry.tab_identity) show that its
        session spoke a voice notification at spoken_at: its color then changes over the next
        minute (choose_speaker_icon_color), which the 0.6-second refresh redraws."""
        self.voice_notification_times_by_tab_identity = {
            other_tab_identity: other_spoken_at
            for other_tab_identity, other_spoken_at in self.voice_notification_times_by_tab_identity.items()
            if spoken_at - other_spoken_at < SPEAKER_ICON_COLOR_STOPS[-1][0]}
        self.voice_notification_times_by_tab_identity[tab_identity] = spoken_at
        self.redraw_visible_rows()

    @objc.python_method
    def choose_speaker_icon_color_of_tab_row(self, item, now):
        """Returns the color of a tab row's speaker icon now, in the list's light or dark mode (choose_speaker_icon_color)."""
        spoken_at = self.voice_notification_times_by_tab_identity.get(item.entry.tab_identity)
        return choose_speaker_icon_color(None if spoken_at is None else now - spoken_at,
                                         appearance_is_dark(self.outline_view.effectiveAppearance()))

    @objc.python_method
    def tab_row_shows_the_voice_notifications_icon(self, item):
        """Whether the row is a tab row whose session has voice notifications on."""
        return item.kind == "tab" and session_has_voice_notifications(self.voice_notification_settings, item.entry.tab_identity)

    @objc.python_method
    def change_voice_notifications_of_the_row_under_a_click(self, event):
        """Turns voice notifications on or off for the session of the tab row whose speaker icon
        column a click went down on, and returns whether it did."""
        point = self.outline_view.convertPoint_fromView_(event.locationInWindow(), None)
        row = self.outline_view.rowAtPoint_(point)
        item = self.outline_view.itemAtRow_(row) if row >= 0 else None
        row_view = self.row_views_by_item_key.get(item.key) if item is not None and item.kind == "tab" else None
        if row_view is None:
            return False
        column_view = row_view.column_views["voice_notifications_icon"]
        if column_view.isHidden() or not NSMouseInRect(column_view.convertPoint_fromView_(event.locationInWindow(), None),
                                                       column_view.bounds(), column_view.isFlipped()):
            return False
        # No row was clicked to show it: a click on a row right after this one is no double-click of an earlier row.
        self.item_under_first_click = None
        self.owner.change_voice_notifications_of_tabs([item.entry.tab_identity],
                                                      not self.tab_row_shows_the_voice_notifications_icon(item))
        return True

    @objc.python_method
    def find_or_make_item(self, kind, item_id, entry, live_keys):
        key = (kind, item_id)
        item = self.items_by_key.get(key)
        if item is None:
            item = self.hidden_items_by_key.pop(key, None)
            if item is None:
                item = OutlineListItem.alloc().initWithKind_itemId_(kind, item_id)
            self.items_by_key[key] = item
        item.entry = entry
        live_keys.add(key)
        return item

    @objc.python_method
    def set_child_items(self, parent_item, child_items):
        parent_item.child_items = child_items
        for child_item in child_items:
            child_item.parent_item = parent_item

    @objc.python_method
    def list_children_by_parent(self):
        """Returns {parent item, or None for the top level: its child items in order}, which is
        what the outline view shows, since every rebuild either leaves it the same or passes it on.
        Two of them are equal when the rows' structure is: the same rows, in the same order."""
        return {None: self.top_level_items + [self.new_window_row_item],
                **{item: list(item.child_items) for item in self.list_all_items()}}

    @objc.python_method
    def update_rows_in_place(self, children_before_by_parent, children_after_by_parent):
        """Takes the outline view from the rows it shows (children_before_by_parent) to the
        rebuilt ones (children_after_by_parent) by removing, moving and inserting only the rows
        that went, moved or came, so the other rows keep their views, layout and drawing: Hide
        Idle, Show Idle, the search, a terminal tab opening or closing, a sort, a snapshot that
        reorders rows under a sort. reloadData would lay out and draw every row again.

        Returns False when that isn't enough and reload_and_restore_expansion has to do it, having
        changed nothing: a row changed parent (monitor rows came or went), a row got its first rows
        below it or lost its last (the outline view keeps whether a row can open), or rows changed
        below a row that isn't listed (inside a collapsed monitor). Also False after AppKit refused
        a change; the reload then puts right whatever it had done.

        Args:
            children_before_by_parent: list_children_by_parent's, from before the rebuild.
            children_after_by_parent: list_children_by_parent's, from after it.
        """
        parent_before_by_item = {child: parent for parent, children in children_before_by_parent.items() for child in children}
        parent_after_by_item = {child: parent for parent, children in children_after_by_parent.items() for child in children}
        if any(parent_before_by_item[item] is not parent for item, parent in parent_after_by_item.items()
               if item in parent_before_by_item):
            return False
        # (parent, indexes of the rows that went, moves of the rows that stay, indexes of the rows that came)
        changes = []
        for parent, children_before in children_before_by_parent.items():
            if parent is not None and parent not in parent_after_by_item:
                continue  # the parent went, and its rows with it
            children_after = children_after_by_parent[parent]
            children_before_set, children_after_set = set(children_before), set(children_after)
            went = [index for index, child in enumerate(children_before) if child not in children_after_set]
            came = [index for index, child in enumerate(children_after) if child not in children_before_set]
            # Also for a parent whose rows all stay: hiding a tab can reorder the windows under a sort by memory, say.
            moves = list_moves_that_reorder([child for child in children_before if child in children_after_set],
                                            [child for child in children_after if child in children_before_set])
            if not went and not came and not moves:
                continue
            if parent is not None and (not children_before or not children_after or self.outline_view.rowForItem_(parent) < 0):
                return False
            changes.append((parent, went, moves, came))

        def change_the_rows():
            self.outline_view.beginUpdates()
            try:
                # The rows that went, then the moves among those left, then the rows that came, at their final places.
                for parent, went, moves, came in changes:
                    if went:
                        self.outline_view.removeItemsAtIndexes_inParent_withAnimation_(
                            build_index_set(went), parent, NSTableViewAnimationEffectNone)
                    for from_index, to_index in moves:
                        self.outline_view.moveItemAtIndex_inParent_toIndex_inParent_(from_index, parent, to_index, parent)
                    if came:
                        self.outline_view.insertItemsAtIndexes_inParent_withAnimation_(
                            build_index_set(came), parent, NSTableViewAnimationEffectNone)
            finally:
                self.outline_view.endUpdates()
        try:
            # Without the outline view's slide, which moved rows would otherwise get for about 0.4 s.
            run_without_animation(change_the_rows)
        except objc.error as error:
            print(f"agent-command-tab: the rows couldn't be changed in place, so they are reloaded ({error})", flush=True)
            return False
        run_without_animation(lambda: self.apply_expansion_state(
            [children_after_by_parent[parent][index] for parent, _, _, came in changes for index in came]))
        self.redraw_visible_rows()  # a row's tree connector follows whether it is its window's last
        return True

    @objc.python_method
    def reload_and_restore_expansion(self):
        """Reloads the rows, then restores each item's expansion and the selection."""
        selected_items = self.list_selected_items()
        self.outline_view.reloadData()
        self.apply_expansion_state(self.top_level_items)
        surviving_rows = [self.outline_view.rowForItem_(item) for item in selected_items
                          if item.key in self.items_by_key]
        visible_surviving_rows = [row for row in surviving_rows if row >= 0]
        if visible_surviving_rows:
            self.outline_view.selectRowIndexes_byExtendingSelection_(build_index_set(visible_surviving_rows), False)

    @objc.python_method
    def apply_expansion_state(self, items):
        """Expands or collapses each item as recorded, parents before children.

        reloadData keeps the expansion of item objects it already knows, and NSOutlineView
        ignores expanding an item whose parent is collapsed, so both directions are set
        explicitly, top-down.
        """
        was_applying = self.applying_expansion_state
        self.applying_expansion_state = True
        try:
            for item in items:
                if not item.child_items:
                    continue
                if item.key in self.collapsed_item_keys:
                    self.outline_view.collapseItem_(item)
                else:
                    self.outline_view.expandItem_(item)
                    self.apply_expansion_state(item.child_items)
        finally:
            self.applying_expansion_state = was_applying

    # NSOutlineView reports every expansion change here, including its own Left and Right arrow
    # handling, so the controller's record always matches what is on screen. Collapsing a monitor
    # row also reports its windows collapsing; only the row that changed first (the one whose
    # "will" notification came first) is recorded, so its windows keep their own state.

    def outlineViewItemWillExpand_(self, notification):
        self.note_expansion_change_starting(notification.userInfo()["NSObject"])

    def outlineViewItemWillCollapse_(self, notification):
        self.note_expansion_change_starting(notification.userInfo()["NSObject"])

    def outlineViewItemDidExpand_(self, notification):
        self.record_expansion_change(notification.userInfo()["NSObject"], True)

    def outlineViewItemDidCollapse_(self, notification):
        self.record_expansion_change(notification.userInfo()["NSObject"], False)

    @objc.python_method
    def note_expansion_change_starting(self, item):
        if self.item_whose_expansion_is_changing is None:
            self.item_whose_expansion_is_changing = item

    @objc.python_method
    def record_expansion_change(self, item, is_expanded):
        if self.item_whose_expansion_is_changing is not None and item is not self.item_whose_expansion_is_changing:
            return  # a descendant reported along with the row that actually changed
        self.item_whose_expansion_is_changing = None
        if item.kind == "tab":
            # A tab row's process rows follow whether it is open (open_tab_item_keys); one the
            # outline view collapses itself (the Left arrow key) closes.
            if not is_expanded and not self.applying_expansion_state:
                self.set_tab_rows_open([item], False)
            return
        key = item.key
        if is_expanded:
            self.collapsed_item_keys.discard(key)
        else:
            self.collapsed_item_keys.add(key)
        if self.applying_expansion_state:
            return
        if is_expanded:
            self.apply_expansion_state(item.child_items)  # children come back as they were
        self.redraw_visible_rows()
        self.on_rows_size_changed()
        self.on_snapshot_expansion_or_selection_changed()

    @objc.python_method
    def list_is_on_screen(self):
        """False for the closed dropdown and the hidden sidebar: their rows are redrawn when they appear."""
        window = self.outline_view.window()
        return window is not None and window.isVisible()

    @objc.python_method
    def redraw_visible_rows(self):
        """Refills the rows on screen; fill_row_view skips rows whose look didn't change."""
        if self.list_is_on_screen():
            self.fill_visible_rows()

    @objc.python_method
    def fill_visible_rows(self):
        visible_rows = self.outline_view.rowsInRect_(self.outline_view.visibleRect())
        for row in range(visible_rows.location, visible_rows.location + visible_rows.length):
            row_view = self.outline_view.viewAtColumn_row_makeIfNecessary_(0, row, False)
            item = self.outline_view.itemAtRow_(row)
            if row_view is not None and item is not None:
                self.fill_row_view(row_view, item)

    def refreshTimerFired_(self, timer):
        """Blinks working dots and keeps elapsed times current, redrawing visible rows only."""
        self.blink_phase_is_dim = not self.blink_phase_is_dim
        if self.snapshot is not None and not self.rename_in_progress and self.list_is_on_screen():
            self.measure_right_columns()  # elapsed times grow
            self.redraw_visible_rows()

    @objc.python_method
    def prepare_to_appear(self):
        """Brings the rows up to date just before the dropdown, the sidebar or the list window is
        shown: rebuilds them when a snapshot or a setting changed them while the list was hidden
        (show_snapshot), then refills them, and asks the search again, which a hidden list doesn't
        as the conversation text changes."""
        self.search_box_search.ask_which_conversations_match()
        if self.rows_wait_for_the_list_to_appear:
            self.rows_wait_for_the_list_to_appear = False
            self.rebuild_rows_from_the_snapshot()
        else:
            self.measure_right_columns()
        self.fill_visible_rows()

    def windowOcclusionStateChanged_(self, notification):
        """Rebuilds rows that waited while the list was hidden as soon as its window is on screen
        again, also when it comes back without prepare_to_appear: a list window restored from the
        Dock, or the app unhidden."""
        if (self.rows_wait_for_the_list_to_appear and notification.object() == self.outline_view.window()
                and self.list_is_on_screen()):
            self.prepare_to_appear()

    def outlineViewFrameChanged_(self, notification):
        """A sidebar or list window made narrower or wider drops or brings back columns at once
        (measure_right_columns), rather than at the next 0.6-second refresh, which could leave the
        tab names squeezed out of view meanwhile."""
        if (self.width_is_set_by_the_user and self.snapshot is not None
                and self.outline_view.bounds().size.width != self.list_width_at_the_last_measure):
            self.measure_right_columns()
            self.redraw_visible_rows()

    # ----- data source -----

    # The outline view's last row is the "+" row, which starts an agent session in a new window.
    # It isn't one of top_level_items, so the list's ordering,
    # expansion and drag code never meet it.

    def outlineView_numberOfChildrenOfItem_(self, outline_view, item):
        return len(self.top_level_items) + 1 if item is None else len(item.child_items)

    def outlineView_child_ofItem_(self, outline_view, index, item):
        if item is None:
            return self.top_level_items[index] if index < len(self.top_level_items) else self.new_window_row_item
        return item.child_items[index]

    def outlineView_isItemExpandable_(self, outline_view, item):
        return bool(item.child_items)

    # ----- drawing rows -----

    def outlineView_viewForTableColumn_item_(self, outline_view, table_column, item):
        # Each item keeps its row view, so rows that come back (Show Idle) or are reloaded (a change
        # update_rows_in_place can't make) get the same views back, and fill_row_view skips those
        # whose look didn't change:
        # reloadData leaves no view for makeViewWithIdentifier_owner_ to reuse, and a new one
        # takes about a millisecond to build and fill.
        row_view = self.row_views_by_item_key.get(item.key)
        if row_view is None:
            row_view = AgentListRowView.alloc().initWithFrame_(NSMakeRect(0, 0, 400, ROW_HEIGHT))
            self.row_views_by_item_key[item.key] = row_view
            row_view.name_text_field.setDelegate_(self)
            row_view.disclosure_button.setTarget_(self)
            row_view.disclosure_button.setAction_("disclosureButtonClicked:")
            row_view.new_window_button.setTarget_(self)
            row_view.new_window_button.setAction_("newWindowButtonClicked:")
        self.fill_row_view(row_view, item)
        return row_view

    def outlineView_rowViewForItem_(self, outline_view, item):
        # Kept per item, as its row view is: in a new outer row view, AppKit would lay out and draw
        # the kept row view again, about twice per row and reload.
        outer_row_view = self.outer_row_views_by_item_key.get(item.key)
        if outer_row_view is None:
            outer_row_view = RowViewWithSelectionOutline.alloc().initWithFrame_(NSZeroRect)
            self.outer_row_views_by_item_key[item.key] = outer_row_view
        return outer_row_view

    # A selected tab row's outline runs on over its process rows, which AppKit doesn't redraw
    # when the selection changes or process rows come and go below it.

    def outlineViewSelectionDidChange_(self, notification):
        self.redraw_selection_outlines()
        self.on_snapshot_expansion_or_selection_changed()  # the pause or resume button acts on the selected rows

    # A row view coming or going matters only while a row is selected: AppKit calls these once for
    # each row view of a reload, and each redraw went over every row view.
    def outlineView_didAddRowView_forRow_(self, outline_view, row_view, row):
        if outline_view.numberOfSelectedRows():
            self.redraw_selection_outlines()

    def outlineView_didRemoveRowView_forRow_(self, outline_view, row_view, row):
        if outline_view.numberOfSelectedRows():
            self.redraw_selection_outlines()

    @objc.python_method
    def redraw_selection_outlines(self):
        self.outline_view.enumerateAvailableRowViewsUsingBlock_(lambda row_view, row: row_view.setNeedsDisplay_(True))

    @objc.python_method
    def row_is_inside_the_selection_outline(self, row):
        """Whether a row is inside a selection outline: it is selected, or it is a process row of
        a selected tab row."""
        if not 0 <= row < self.outline_view.numberOfRows():
            return False
        if self.outline_view.isRowSelected_(row):
            return True
        item = self.outline_view.itemAtRow_(row)
        return item.kind == "process" and self.outline_view.isRowSelected_(self.outline_view.rowForItem_(item.parent_item))

    # ----- selection -----

    def outlineView_selectionIndexesForProposedSelection_(self, outline_view, proposed_selection_indexes):
        """Keeps the window, tab and process rows of a proposed selection (a Shift-click range can
        span a monitor row). Process rows are selected alone or together, but not with window or
        tab rows: then each one's tab is selected instead."""
        selected_items = [item for item in map(outline_view.itemAtRow_, proposed_selection_indexes)  # in row order
                          if item.kind in SELECTABLE_ROW_KINDS]
        if any(item.kind != "process" for item in selected_items):
            selected_items = [item.parent_item if item.kind == "process" else item for item in selected_items]
        return build_index_set(outline_view.rowForItem_(item) for item in selected_items)

    @objc.python_method
    def list_selected_items(self):
        """Returns the items of the selected rows, top to bottom (an NSIndexSet gives its rows in that order)."""
        return [self.outline_view.itemAtRow_(row) for row in self.outline_view.selectedRowIndexes()]

    @objc.python_method
    def list_agent_session_entries_of_the_selected_rows(self):
        """Returns the agent sessions of the selected tab rows, of every tab of the selected window
        rows (also collapsed ones, and tabs whose rows Hide Idle hides) and of the tabs of the
        selected process rows, once each, in list order."""
        entry_by_session_id = {}
        for item in self.list_selected_items():
            agent_session_entries = (sort_agent_session_entries(item.entry.agent_sessions, self.list_sort_order,
                                                                self.list_sort_order_is_reversed)
                                     if item.kind == "window" else [item.parent_item.entry] if item.kind == "process"
                                     else [item.entry])
            for entry in agent_session_entries:
                entry_by_session_id.setdefault(entry.session_id, entry)
        return list(entry_by_session_id.values())

    @objc.python_method
    def row_can_open(self, item):
        """Whether the row has an arrow: a monitor or window row (it has rows below it), or a tab
        row whose agent started processes."""
        if item.kind == "tab":
            return bool(item.entry.child_processes)
        return item.kind != "process" and bool(item.child_items)

    @objc.python_method
    def row_is_open(self, item):
        """Whether the row's arrow points down: an expanded monitor or window row, or an open tab row."""
        return self.tab_row_is_open(item) if item.kind == "tab" else item.key not in self.collapsed_item_keys

    @objc.python_method
    def tab_row_is_open(self, item):
        """Whether a tab row shows its process rows: it was opened, and its agent has started processes."""
        return item.kind == "tab" and item.key in self.open_tab_item_keys and self.row_can_open(item)

    @objc.python_method
    def toggle_row(self, item):
        """Opens or closes just this row: a monitor's or window's rows below it, or a tab's process rows."""
        if item.kind == "tab":
            self.set_tab_rows_open([item], not self.tab_row_is_open(item))
        else:
            self.toggle_expansion(item)

    @objc.python_method
    def open_or_close_selected_tab_rows_for_arrow_key(self, characters):
        """The Right arrow key opens the selected tab rows and the Left arrow key closes them, as
        their arrow buttons do, when every selected row is a tab row that can open and one of
        them would change: a closed tab row has no process rows below it, so the outline view's
        own handling finds nothing to open. Returns whether it did;
        otherwise the outline view handles the key (a window row's rows, say).

        Args:
            characters: The key event's charactersIgnoringModifiers.
        """
        is_open = {NSRightArrowFunctionKey: True, NSLeftArrowFunctionKey: False}.get(characters)
        selected_items = self.list_selected_items()
        if (is_open is None or not selected_items
                or not all(item.kind == "tab" and self.row_can_open(item) for item in selected_items)
                or all(self.tab_row_is_open(item) == is_open for item in selected_items)):
            return False
        self.set_tab_rows_open(selected_items, is_open)
        return True

    @objc.python_method
    def handle_key_press(self, characters, modifier_flags):
        """Handles the list's own keys; returns whether it did, otherwise the outline view handles
        the key (moving the selection, or typing a name's first letters to select its row).

        - Right and Left arrows open and close the selected tab rows (open_or_close_selected_tab_rows_for_arrow_key);
          Left on selected process rows selects their tabs, as in Finder's lists.
        - Return or Enter shows the selected tab or window, or a selected process row's tab, as a
          double-click does.
        - Delete or Forward Delete kills the selected rows' agent sessions, or the selected
          processes, asking first unless a Yes was remembered for the key
          (kill_the_agent_sessions_of_the_selected_rows).
        - Esc closes the list and gives the keyboard back to the app that had it.
          With several rows selected, it first keeps only the last one selected.
        - Command-F or "/" puts the keyboard in the search box at the top of the list (on_search_keys_pressed).
        - R, Command-R or Command-Shift-R renames the one selected tab or window row.
          An R typed within SECONDS_BETWEEN_LETTERS_OF_A_TYPED_NAME of another letter goes on
          selecting a row by name instead, or it would rename the row the first letters chose
          and the next letters would replace its title.

        The others are left to AppKit while Command, Option or Control is held: Control-Return
        opens the selected row's menu (macOS's context menu key, from macOS 15), which AppKit
        sends to the outline view's showContextMenuForSelection_ without a keyDown_.

        Args:
            characters: The key event's charactersIgnoringModifiers.
            modifier_flags: The key event's modifierFlags.
        """
        if self.open_or_close_selected_tab_rows_for_arrow_key(characters):
            return True
        selected_items = self.list_selected_items()
        process_rows_alone_are_selected = bool(selected_items) and all(item.kind == "process" for item in selected_items)
        if characters == NSLeftArrowFunctionKey and process_rows_alone_are_selected:
            self.outline_view.selectRowIndexes_byExtendingSelection_(
                build_index_set(self.outline_view.rowForItem_(item.parent_item) for item in selected_items), False)
            return True
        is_plain_key = not modifier_flags & (NSEventModifierFlagCommand | NSEventModifierFlagOption | NSEventModifierFlagControl)
        if ((is_a_command_press_of_letter(SEARCH_KEY, characters, modifier_flags) or characters == SEARCH_KEY_ALONE and is_plain_key)
                and self.on_search_keys_pressed()):
            return True
        if ((is_a_command_press_of_letter(RENAME_KEY, characters, modifier_flags)
             or characters == RENAME_KEY and is_plain_key
             and time.time() - self.last_name_letter_typed_at >= SECONDS_BETWEEN_LETTERS_OF_A_TYPED_NAME)
                and self.rename_the_selected_row()):
            return True
        if not is_plain_key:
            return False
        if characters in (NSCarriageReturnCharacter, NSEnterCharacter):
            return self.show_the_selected_row()
        if characters in (NSDeleteCharacter, NSDeleteFunctionKey):
            if process_rows_alone_are_selected:
                self.kill_processes(list_sessions_and_processes_of_process_rows(selected_items), "kill_process_with_the_delete_key")
                return True
            return self.kill_the_agent_sessions_of_the_selected_rows()
        if characters == ESCAPE_CHARACTER:
            if len(selected_items) > 1:
                self.outline_view.selectRowIndexes_byExtendingSelection_(build_index_set([self.outline_view.selectedRow()]), False)
            else:
                self.owner.close_the_list_after_escape(self)
            return True
        if characters and characters.isprintable():  # the outline view takes it as a letter of a name typed to select a row
            self.last_name_letter_typed_at = time.time()
        return False

    @objc.python_method
    def show_the_selected_row(self):
        """Shows the selected tab or window, or a selected process row's tab, as a double-click
        does; of several selected rows, the last one selected, whose menu Control-Return opens.
        Returns whether there was one to show."""
        selected_row = self.outline_view.selectedRow()
        return self.show_the_row_or_its_tab(self.outline_view.itemAtRow_(selected_row) if selected_row >= 0 else None)

    @objc.python_method
    def show_the_selected_row_once_the_rows_show_the_search_box_search(self):
        """Return in the search box: shows the selected row (show_the_selected_row) when the rows
        show the search box's search and have one. Otherwise the Return waits while the core is
        still answering: the rows still show the text the box held before, whose selected row
        that earlier text found, or they show the box's text without a row to show (its title
        matches alone, after search_box_search.SECONDS_THE_ROWS_WAIT_FOR_THE_CONVERSATION_MATCHES,
        or an earlier answer while the core answers again). Rows then built for the box's search
        have their selected row shown, when they have one: the first tab row found unless the
        selected row still shows (select_a_row_when_the_rows_were_built_for_another_search). The
        wait ends with the core's answer at the latest, and before that when the box's text or its
        "aA" checkbox changes (stop_a_return_in_the_search_box_from_waiting) or another row is
        shown (show_item)."""
        if not (self.search_box_search.rows_show_the_search_box_search() and self.show_the_selected_row()):
            self.return_in_the_search_box_waits_for_its_rows = self.search_box_search.request_is_under_way

    @objc.python_method
    def show_the_row_or_its_tab(self, item):
        """Shows a tab or window row's item, or a process row's tab (Return, a double-click);
        returns whether it showed one."""
        if item is not None and item.kind == "process":
            item = item.parent_item  # its tab
        if item is None or item.kind not in ("window", "tab"):
            return False
        self.show_item(item)
        return True

    @objc.python_method
    def select_the_first_asking_tab_or_else_the_previous_tab(self):
        """Selects the first tab row, top to bottom, whose agent asks a question, or while no agent
        asks, the row of the previous tab: of the listed tabs other than the one in front, the one
        last seen in front, so that Return goes back to it and the shortcut and Return again come
        back, as Command-Tab does between apps. While another app is in front, no tab is, so the
        previous tab is the one used last. With no previous tab (no other listed tab was seen in
        front since the app started), it selects the row of the tab in front. It opens the
        collapsed monitor and window rows above the row and scrolls to it: the global shortcut does
        this as it shows the list. The selection stays as it is while none of these rows is listed
        (Hide Idle hides idle tabs' rows)."""
        tab_items = [item for item in self.list_all_items() if item.kind == "tab"]
        previously_seen_tab_items = [item for item in tab_items
                                     if not item.entry.is_in_front and item.entry.last_time_tab_was_seen is not None]
        tab_item = (next((item for item in tab_items if item.entry.status == "asking"), None)
                    or max(previously_seen_tab_items, key=lambda item: item.entry.last_time_tab_was_seen, default=None)
                    or next((item for item in tab_items if item.entry.is_in_front), None))
        if tab_item is not None:
            self.select_row_alone_and_scroll_to_it(tab_item)

    @objc.python_method
    def select_window_once_it_shows(self, window_id):
        """Selects the first tab row of a window the "+" row opened, as
        select_the_first_asking_tab_or_else_the_previous_tab selects a row, once the window is in a snapshot: it is listed only after its agent has
        started (in the folder of another window, it looked like that
        window). It waits SECONDS_TO_WAIT_FOR_A_NEW_WINDOW_TO_SHOW at most for the window to show;
        a list that isn't on screen then selects it when it appears, within
        SECONDS_A_LIST_MAY_SELECT_A_NEW_WINDOW of the "+"."""
        self.window_waited_for = (window_id, time.time())
        self.window_that_showed = None

    @objc.python_method
    def note_whether_the_window_waited_for_showed(self):
        """Once the snapshot has the window select_window_once_it_shows waits for, has the next
        rebuild select its tab row (select_the_window_that_showed), and past
        SECONDS_TO_WAIT_FOR_A_NEW_WINDOW_TO_SHOW without it, stops waiting. Checked for every
        snapshot, also one a hidden list only keeps, so the wait ends when the window shows rather
        than when the list next appears."""
        if self.window_waited_for is None:
            return
        window_id, opened_at = self.window_waited_for
        if time.time() - opened_at > SECONDS_TO_WAIT_FOR_A_NEW_WINDOW_TO_SHOW:
            self.window_waited_for = None
        elif any(window_entry.window_id == window_id for monitor_entry in self.snapshot.monitors
                 for window_entry in monitor_entry.windows):
            self.window_that_showed = self.window_waited_for
            self.window_waited_for = None

    @objc.python_method
    def select_the_window_that_showed(self):
        """Selects the first tab row of the window note_whether_the_window_waited_for_showed found,
        once, unless SECONDS_A_LIST_MAY_SELECT_A_NEW_WINDOW have passed since the "+" opened it;
        while Hide Idle hides the window's rows, it waits for them, within that time."""
        if self.window_that_showed is None:
            return
        window_id, opened_at = self.window_that_showed
        if time.time() - opened_at > SECONDS_A_LIST_MAY_SELECT_A_NEW_WINDOW:
            self.window_that_showed = None
            return
        window_item = self.items_by_key.get(("window", window_id))
        if window_item is not None and window_item.child_items:
            self.window_that_showed = None
            self.select_row_alone_and_scroll_to_it(window_item.child_items[0])

    @objc.python_method
    def move_the_selection_among_tab_rows(self, step):
        """Selects the tab row step rows below the selected row (above for a negative step), among
        the listed tab rows, and scrolls to it: Up and Down in the search box. With no tab row
        selected, Down selects the first and Up the last; at either end the selection stays."""
        tab_items = [item for item in self.list_all_items() if item.kind == "tab"]
        if not tab_items:
            return
        selected_row = self.outline_view.selectedRow()
        selected_item = self.outline_view.itemAtRow_(selected_row) if selected_row >= 0 else None
        if selected_item in tab_items:
            index = min(max(tab_items.index(selected_item) + step, 0), len(tab_items) - 1)
        else:
            index = 0 if step > 0 else len(tab_items) - 1
        self.select_row_alone_and_scroll_to_it(tab_items[index])

    @objc.python_method
    def select_row_alone_and_scroll_to_it(self, item):
        """Selects only the item's row and scrolls to it, first expanding the collapsed rows above
        it (its monitor and window rows)."""
        ancestors = []
        parent_item = item.parent_item
        while parent_item is not None:
            ancestors.insert(0, parent_item)
            parent_item = parent_item.parent_item
        for ancestor in ancestors:  # top down: a row inside a collapsed one can't be expanded
            if not self.outline_view.isItemExpanded_(ancestor):
                self.toggle_expansion(ancestor)
        row = self.outline_view.rowForItem_(item)
        if row >= 0:
            self.outline_view.selectRowIndexes_byExtendingSelection_(build_index_set([row]), False)
            self.outline_view.scrollRowToVisible_(row)

    @objc.python_method
    def rename_the_selected_row(self):
        """Renames the selected tab or window row, as its menu's Rename does, when it is the only
        selected row. Returns whether it was."""
        selected_items = self.list_selected_items()
        if len(selected_items) != 1 or selected_items[0].kind not in ("window", "tab"):
            return False
        self.begin_rename(selected_items[0])
        return True

    @objc.python_method
    def kill_the_agent_sessions_of_the_selected_rows(self):
        """Kills the agent session of a selected tab row, or those of several selected rows or of
        a window row's tabs, as Kill session and Kill sessions do. It asks first, unless a Yes with
        "Remember my choice" was given for the Delete key itself: that choice is kept apart from
        the menu's Kill, so a Yes remembered there doesn't let a key, easy to press by mistake,
        kill without asking. Returns whether there was one to kill ("exited" rows have none)."""
        selected_items = self.list_selected_items()
        if len(selected_items) == 1 and selected_items[0].kind == "tab":
            if selected_items[0].entry.status == "exited":
                return False
            self.kill_agent_session(selected_items[0].entry, "kill_with_the_delete_key")
            return True
        agent_session_entries = [entry for entry in self.list_agent_session_entries_of_the_selected_rows() if entry.status != "exited"]
        if not agent_session_entries:
            return False
        self.kill_agent_sessions(agent_session_entries, "kill_with_the_delete_key")
        return True

    def outlineView_typeSelectStringForTableColumn_item_(self, outline_view, table_column, item):
        # Typing a name's first letters selects its row, as in Finder's lists; window and tab rows only, not
        # the commands of process rows. The names as their rows show them, without building the rest of each row's texts.
        if item.kind == "tab":
            return item.entry.tab_title
        return build_window_title_shown_in_the_list(item.entry) if item.kind == "window" else None

    def disclosureButtonClicked_(self, sender):
        row = self.outline_view.rowForView_(sender)
        item = self.outline_view.itemAtRow_(row) if row >= 0 else None
        if item is not None and self.row_can_open(item):
            self.toggle_row(item)

    @objc.python_method
    def measure_fully_expanded_list_height(self):
        """Returns the height of the rows the list has with every row expanded (list_all_items),
        with the process rows of the open tab rows, and the "+" row."""
        return (len(self.list_all_items()) + 1) * ROW_HEIGHT

    @objc.python_method
    def build_is_last_child_at_each_level(self, item):
        levels = []
        while item.parent_item is not None:
            levels.append(item.parent_item.child_items[-1] is item)
            item = item.parent_item
        return list(reversed(levels))

    @objc.python_method
    def build_row_text_parts(self, item):
        is_last_child_at_each_level = self.build_is_last_child_at_each_level(item)
        if item.kind == "tab":
            return build_agent_session_row_text_parts(item.entry, is_last_child_at_each_level, time.time())
        if item.kind == "process":
            return build_child_process_row_text_parts(item.entry, is_last_child_at_each_level, time.time())
        if item.kind == "window":
            return build_window_row_text_parts(item.entry, is_last_child_at_each_level, self.row_is_open(item))
        if item.kind == "new_window":  # the "+" row draws only its button
            return RowTextParts("", "", "gray", False, "", "")
        return build_monitor_row_text_parts(item.entry)

    @objc.python_method
    def fill_row_view(self, row_view, item):
        if row_view.name_text_field.isEditable():
            return  # never overwrite text the user is typing
        parts = self.build_row_text_parts(item)
        is_in_front = item.kind == "tab" and item.entry.is_in_front
        shows_disclosure_button = self.row_can_open(item)
        # A working dot blinks by its field's opacity alone, which needs neither a refill nor a
        # layout, so a blink isn't part of the look.
        dot_alpha = DIM_DOT_ALPHA if parts.dot_blinks and self.blink_phase_is_dim else 1.0
        if row_view.dot_text_field.alphaValue() != dot_alpha:
            row_view.dot_text_field.setAlphaValue_(dot_alpha)
        # A tab row the search shows only because its conversation holds the text is dimmed, by its opacity alone.
        row_alpha = (CONVERSATION_ONLY_MATCH_ROW_ALPHA
                     if item.kind == "tab" and tab_row_matches_only_by_its_conversation(
                         item.entry, item.parent_item.entry, self.search_box_search.shown_search)
                     else 1.0)
        if row_view.alphaValue() != row_alpha:
            row_view.setAlphaValue_(row_alpha)
        # The current tab's row shows the bar at its left edge.
        if row_view.current_tab_bar_view.isHidden() == is_in_front:
            row_view.current_tab_bar_view.setHidden_(not is_in_front)
        # Everything else the row's look depends on: an unchanged row is neither refilled nor laid out
        # again, which keeps the 0.6-second refresh cheap with many rows. The text of a column that
        # doesn't show (its width is 0) is no part of the look, so a time nobody sees doesn't refill
        # the row as it grows.
        # The speaker icon's color, to the hundredth, so a row is refilled only when it changes visibly.
        speaker_icon_color = (tuple(round(component, 2) for component in self.choose_speaker_icon_color_of_tab_row(item, time.time()))
                              if self.tab_row_shows_the_voice_notifications_icon(item) else None)
        look = (parts._replace(**{parts_field_name: "" for column_name, parts_field_name in TAB_ROW_COLUMNS
                                  if parts_field_name and not self.column_widths[column_name]}),
                item.kind, is_in_front, shows_disclosure_button, self.row_is_open(item),
                tuple(self.column_widths.values()), bool(item.child_items), speaker_icon_color)
        if look == row_view.look:
            return
        row_view.look = look
        row_view.prefix_text_field.setAttributedStringValue_(NSAttributedString.alloc().initWithString_attributes_(
            parts.connector_text, {NSFontAttributeName: self.regular_font,
                                   NSForegroundColorAttributeName: NSColor.tertiaryLabelColor()}))
        row_view.shows_disclosure_button = shows_disclosure_button
        if shows_disclosure_button:
            show_symbol_on_button(row_view.disclosure_button, *DISCLOSURE_ARROW_LOOKS[self.row_is_open(item)],
                                  point_size=DISCLOSURE_ARROW_POINT_SIZE)
        row_view.dot_text_field.setAttributedStringValue_(NSAttributedString.alloc().initWithString_attributes_(
            build_dot_text(parts.dot_glyph), {NSFontAttributeName: self.regular_font,
                                              NSForegroundColorAttributeName: build_color_from_name(parts.dot_color_name)}))
        # Only the dot, the lights and the icons say what they mean; the row as a whole has no hover text.
        row_view.dot_text_field.setToolTip_(parts.dot_tool_tip or None)
        row_view.details_text_field.setToolTip_(parts.details_tool_tip or None)
        # The tab in front's name is bold, in the same color as the others (its row also shows the
        # current tab's bar: CurrentTabBarView). A process row's command is gray.
        row_view.name_text_field.setAttributedStringValue_(NSAttributedString.alloc().initWithString_attributes_(
            parts.name_text, {NSFontAttributeName: self.choose_name_font(item), NSForegroundColorAttributeName:
                              NSColor.secondaryLabelColor() if item.kind == "process" else NSColor.labelColor(),
                              NSParagraphStyleAttributeName: self.truncating_paragraph_style}))
        secondary_text_attributes = {NSFontAttributeName: self.regular_font,
                                     NSForegroundColorAttributeName: build_color_from_name(parts.details_color_name)}
        # Alignment goes in the text itself: styled text overrides a field's own alignment.
        right_aligned_secondary_text_attributes = dict(
            secondary_text_attributes, **{NSParagraphStyleAttributeName: self.right_aligned_paragraph_style})
        row_view.details_text_field.setAttributedStringValue_(NSAttributedString.alloc().initWithString_attributes_(
            parts.details_text,
            right_aligned_secondary_text_attributes if item.kind == "window" else secondary_text_attributes))
        row_view.details_are_right_aligned = item.kind == "window"
        # The columns' texts in the names' color rather than gray.
        column_text_attributes = {NSFontAttributeName: self.regular_font, NSForegroundColorAttributeName: NSColor.labelColor()}
        right_aligned_column_text_attributes = dict(
            column_text_attributes, **{NSParagraphStyleAttributeName: self.right_aligned_paragraph_style})
        for column_name, parts_field_name in TAB_ROW_COLUMNS:
            column_view = row_view.column_views[column_name]
            if column_name == "voice_notifications_icon":
                column_view.setImage_(self.voice_notifications_icon if speaker_icon_color else None)
                if speaker_icon_color:  # the symbol is a template image, drawn in this color
                    column_view.setContentTintColor_(NSColor.colorWithSRGBRed_green_blue_alpha_(*speaker_icon_color, 1.0))
                column_view.setToolTip_(VOICE_NOTIFICATIONS_ICON_TOOL_TIPS[bool(speaker_icon_color)] if item.kind == "tab" else None)
            elif parts_field_name is None:
                column_view.setImage_(self.find_agent_tool_icon(parts.agent_tool_name) if parts.agent_tool_name else None)
                column_view.setToolTip_(describe_agent_tool_icon(parts.agent_tool_name) if parts.agent_tool_name else None)
            else:
                column_text = NSMutableAttributedString.alloc().initWithString_attributes_(
                    getattr(parts, parts_field_name), column_text_attributes if column_name in LEFT_ALIGNED_COLUMN_NAMES
                    else right_aligned_column_text_attributes)
                if parts_field_name == "context_text" and parts.context_fill_percent_color_name:
                    # Only the share in parentheses is colored, amber from 50% and red from 75%.
                    share_start = parts.context_text.index("(")
                    column_text.addAttribute_value_range_(NSForegroundColorAttributeName,
                                                          build_color_from_name(parts.context_fill_percent_color_name),
                                                          (share_start, len(parts.context_text) - share_start))
                if parts_field_name == "state_text" and parts.state_color_name:
                    column_text.addAttributes_range_({
                        NSForegroundColorAttributeName: build_color_from_name(parts.state_color_name),
                        NSFontAttributeName: self.semibold_font if parts.state_text_is_semibold else self.regular_font},
                        (0, len(parts.state_text)))
                column_view.setAttributedStringValue_(column_text)
        row_view.column_widths = dict(self.column_widths)
        row_view.shows_columns = item.kind in ("tab", "process")
        row_view.name_runs_over_empty_columns = item.kind == "process"
        row_view.tree_line_x = self.measure_tree_line_x() if item.kind == "new_window" else None
        row_view.setNeedsLayout_(True)

    @objc.python_method
    def find_agent_tool_icon(self, agent_tool_name):
        """Returns the tool's drawn icon, or its name as a small image for a tool without one."""
        if agent_tool_name not in self.agent_tool_icons_by_name:
            self.agent_tool_icons_by_name[agent_tool_name] = build_text_image(agent_tool_name, self.regular_font)
        return self.agent_tool_icons_by_name[agent_tool_name]

    @objc.python_method
    def measure_tree_line_x(self):
        """Returns the x of the tree's vertical line, the middle of a top-level row's child's
        connector's first character, "├" (a label's text starts half its insets inside the field)."""
        return ROW_LEFT_MARGIN + TEXT_FIELD_INSETS / 2 + self.measure_text_width(
            build_tree_connector_text([False])[0], self.regular_font) / 2

    @objc.python_method
    def measure_text_width(self, text, font):
        """Returns the text's width in points in this font. Widths are kept, since the same texts
        ("idle", "2m", a tab's name) are measured again for every snapshot, every 0.6-second
        refresh and every refit of the dropdown; the list starts over
        once it keeps LARGEST_NUMBER_OF_KEPT_TEXT_WIDTHS, as elapsed times keep making new texts."""
        key = (text, font)
        width = self.text_widths_by_text_and_font.get(key)
        if width is None:
            if len(self.text_widths_by_text_and_font) >= LARGEST_NUMBER_OF_KEPT_TEXT_WIDTHS:
                self.text_widths_by_text_and_font.clear()
            width = NSAttributedString.alloc().initWithString_attributes_(text, {NSFontAttributeName: font}).size().width
            self.text_widths_by_text_and_font[key] = width
        return width

    @objc.python_method
    def measure_name_x(self, connector_text, dot_glyph):
        """Returns where a row's name starts, as AgentListRowView.layout places it: after the
        left margin, the tree connector's field, the arrow's room and the dot's field (each field
        its text and TEXT_FIELD_INSETS, which is up to a point more than AppKit adds, so this
        never falls short)."""
        return (ROW_LEFT_MARGIN + self.measure_text_width(connector_text, self.regular_font) + TEXT_FIELD_INSETS
                + DISCLOSURE_ARROW_SLOT_WIDTH + self.measure_text_width(build_dot_text(dot_glyph), self.regular_font)
                + TEXT_FIELD_INSETS + GAP_AFTER_PREFIX)

    @objc.python_method
    def measure_right_columns(self):
        """Sets each TAB_ROW_COLUMNS column's width to fit its widest text and its title, or 0 when
        the settings hide it or no row has text for it (no context size known yet; the Last Msg
        column counts the times that working agents' rows don't show). In the dropdown, a shown
        column is at least as wide as LONGEST_TEXT_BY_COLUMN_FIELD_NAME's text, so the dropdown's
        width doesn't follow the numbers and states; the sidebar and the list window, whose width
        the user sets, leave that room to the names, but keep a little spare room in each column
        and shrink one only when its texts get clearly narrower (choose_room_for_a_columns_texts),
        so the columns don't move as numbers change by a digit. The tool icon column's width fits the widest tool
        icon, or is 0 when all agent sessions use the same tool; the speaker icon column's fits the
        speaker whenever there are rows. A narrow sidebar or window then
        drops columns in COLUMN_NAMES_IN_DROP_ORDER to keep room for names."""
        self.list_width_at_the_last_measure = self.outline_view.bounds().size.width
        # The rows Hide Idle doesn't hide; during a search, every tab's, since any may match, so the
        # columns don't change width as the search's text does.
        agent_session_entries = [entry for _, _, entry in iterate_agent_session_entries(self.snapshot)
                                 if not tab_row_is_hidden(entry, self.idle_tabs_are_hidden and not self.search_box_search.shown_search.text)
                                 ] if self.snapshot else []
        now = time.time()
        # Process rows too, also those of closed tab rows, so opening one doesn't widen a column.
        all_parts = [build_agent_session_row_text_parts(entry, [], now) for entry in agent_session_entries] + [
            build_child_process_row_text_parts(child_process, [], now)
            for entry in agent_session_entries for child_process in entry.child_processes]
        for column_name, parts_field_name in TAB_ROW_COLUMNS:
            if column_name == "voice_notifications_icon":
                # Whenever there are rows, also while no session has them on, so a click in it can turn them on.
                self.column_widths[column_name] = self.voice_notifications_icon.size().width if agent_session_entries else 0
                continue
            if parts_field_name is None:
                agent_tool_names = {entry.agent_tool_name for entry in agent_session_entries}
                self.column_widths[column_name] = (max(self.find_agent_tool_icon(name).size().width for name in agent_tool_names)
                                                   if len(agent_tool_names) >= 2 else 0)
                continue
            # Each distinct text is measured once; many sessions share "idle" or "2m".
            texts = {getattr(parts, parts_field_name) for parts in all_parts} if column_name in self.shown_columns else set()
            if column_name == "time_since_last_message" and column_name in self.shown_columns:
                # A working agent's row shows no time, but the column keeps the room its time would
                # take: the column would otherwise come and go as turns start and end.
                texts |= {format_elapsed_time(now - entry.last_message_at) for entry in agent_session_entries
                          if entry.last_message_at is not None}
            if any(texts) and not self.width_is_set_by_the_user:  # the dropdown keeps its width as the texts change
                texts.add(LONGEST_TEXT_BY_COLUMN_FIELD_NAME[parts_field_name])
            widest_text_width = max((self.measure_text_width(text, self.regular_font) for text in texts if text), default=0)
            if self.width_is_set_by_the_user:  # spare room, so small changes to the numbers don't move the columns
                widest_text_width = choose_room_for_a_columns_texts(
                    widest_text_width, self.room_for_texts_by_column_name.get(column_name, 0), self.character_width)
                self.room_for_texts_by_column_name[column_name] = widest_text_width
            self.column_widths[column_name] = (TEXT_FIELD_INSETS + max(widest_text_width, self.column_title_widths[column_name])
                                               if widest_text_width else 0)
        if self.width_is_set_by_the_user:
            for column_name in COLUMN_NAMES_IN_DROP_ORDER:
                if self.measure_room_left_for_tab_names() < SMALLEST_TAB_NAME_WIDTH:
                    self.column_widths[column_name] = 0
        self.update_column_titles_row()

    @objc.python_method
    def update_column_titles_row(self):
        """Gives the row of column titles the columns' widths, and has the panel fit the list under
        it when it needs another height. The row is laid out again only when the widths changed:
        the 0.6-second refresh calls this every time."""
        if (self.column_widths != self.column_titles_row_view.column_widths
                # A scroll bar that takes room narrows the list but not the titles row.
                or self.outline_view.frame().size.width != self.column_titles_row_view.laid_out_for_list_width):
            self.column_titles_row_view.column_widths = dict(self.column_widths)
            self.column_titles_row_view.setNeedsLayout_(True)
        if self.measure_column_titles_row_height() != self.column_titles_row_view.frame().size.height:
            self.on_column_titles_row_height_changed()

    @objc.python_method
    def measure_column_titles_row_height(self):
        """Returns the height of the row of column titles: room for one line of titles, or 0 while
        none shows (no tab rows, or every titled column turned off or dropped). Whether a tab row
        shows is read from the items, counting those inside collapsed windows, and not from the
        columns' widths: during a search they stay measured over every tab (measure_right_columns),
        also when it finds none, and the dropdown, fitted to the rows left, can be narrower than
        the titles."""
        if (any(width and COLUMN_TITLES[column_name] for column_name, width in self.column_widths.items())
                and any(item.kind == "tab" for item in self.list_all_items())):
            return COLUMN_TITLE_LINE_HEIGHT + 2 * COLUMN_TITLES_ROW_PADDING
        return 0

    @objc.python_method
    def measure_room_left_for_tab_names(self):
        """Returns the width left for a tab row's name and details beside the right-hand columns."""
        # A tab under a window, under a monitor row while there are several monitors.
        tab_levels_below_the_top = 2 if self.snapshot is not None and snapshot_shows_monitor_rows(self.snapshot) else 1
        deepest_tab_connector = build_tree_connector_text([False] * tab_levels_below_the_top)
        return (self.outline_view.bounds().size.width - self.measure_name_x(deepest_tab_connector, "●") - GAP_BEFORE_DETAILS
                - self.measure_right_columns_width() - ROW_RIGHT_MARGIN)

    @objc.python_method
    def measure_right_columns_width(self):
        """Returns the width of a tab row's right-hand columns with the gaps between them (0-width
        columns are hidden)."""
        shown_column_widths = [width for width in self.column_widths.values() if width]
        return sum(shown_column_widths) + GAP_BETWEEN_COLUMNS * max(len(shown_column_widths) - 1, 0)

    @objc.python_method
    def choose_name_font(self, item):
        """Window and monitor names, and the tab in front, are bold."""
        is_in_front = item.kind == "tab" and item.entry.is_in_front
        return self.bold_font if (is_in_front or item.kind in ("monitor", "window")) else self.regular_font

    @objc.python_method
    def list_all_items(self):
        """Returns every item, also those inside collapsed rows: the rows the list has when fully expanded."""
        all_items = []

        def visit(items):
            for item in items:
                all_items.append(item)
                visit(item.child_items)
        visit(self.top_level_items)
        return all_items

    @objc.python_method
    def measure_widest_row_width(self):
        """Returns the width, in points, that the widest row needs to show all its text, counting
        the rows inside collapsed windows and a window's counts as if it were collapsed, so the
        dropdown keeps one size while rows are expanded and collapsed."""
        measure_text_width = self.measure_text_width
        widest_row_width = 0
        for item in self.list_all_items():
            if item.kind == "process":
                continue  # a command, often long, is cut short to the room the other rows leave it
            # A window as collapsed, since its counts show only then.
            parts = (build_window_row_text_parts(item.entry, self.build_is_last_child_at_each_level(item), False)
                     if item.kind == "window" else self.build_row_text_parts(item))
            row_width = (self.measure_name_x(parts.connector_text, self.widest_dot_glyph if parts.dot_glyph else "")
                         + measure_text_width(parts.name_text, self.choose_name_font(item)) + NAME_FIELD_PADDING
                         + GAP_BEFORE_DETAILS + measure_text_width(parts.details_text + ROOM_FOR_GROWING_DETAILS, self.regular_font)
                         + 2 * TEXT_FIELD_INSETS + ROW_RIGHT_MARGIN)
            if parts.state_text:  # the columns at the right edge
                row_width += GAP_BEFORE_DETAILS + self.measure_right_columns_width()
            widest_row_width = max(widest_row_width, row_width)
        return widest_row_width

    # ----- clicks -----

    @objc.python_method
    def find_clicked_item(self):
        clicked_row = self.outline_view.clickedRow()
        if clicked_row < 0:
            clicked_row = self.row_whose_menu_the_keyboard_opened
        return self.outline_view.itemAtRow_(clicked_row) if clicked_row >= 0 else None

    @objc.python_method
    def open_the_selected_rows_menu_from_the_keyboard(self):
        """Opens the selected row's menu, of several selected rows the last one selected's, as
        a right-click at find_where_the_keyboard_opens_a_rows_menu would. Returns whether a row was
        selected."""
        selected_row = self.outline_view.selectedRow()
        if selected_row < 0:
            return False
        self.outline_view.scrollRowToVisible_(selected_row)
        self.row_whose_menu_the_keyboard_opened = selected_row
        try:  # returns once the menu closes
            self.outline_view.menu().popUpMenuPositioningItem_atLocation_inView_(
                None, self.find_where_the_keyboard_opens_a_rows_menu(selected_row), self.outline_view)
        finally:
            self.row_whose_menu_the_keyboard_opened = -1
        return True

    @objc.python_method
    def find_where_the_keyboard_opens_a_rows_menu(self, row):
        """Returns the point in the outline view where Control-Return opens a row's menu: the middle
        of the row, across from the middle of the Tokens column, where a tab row shows its tokens,
        or the middle of the row while the Tokens column is hidden."""
        row_rect = self.outline_view.rectOfRow_(row)
        placed_columns = place_columns_from_the_right(self.outline_view.frame().size.width - ROW_RIGHT_MARGIN, self.column_widths)
        if "context_tokens" in placed_columns:
            tokens_column_x, tokens_column_width = placed_columns["context_tokens"]
            x = tokens_column_x + tokens_column_width / 2
        else:
            x = row_rect.origin.x + row_rect.size.width / 2
        return (x, row_rect.origin.y + row_rect.size.height / 2)

    def rowClicked_(self, sender):
        current_event = NSApp.currentEvent()
        if current_event is not None and current_event.clickCount() > 1:
            return  # the second click of a double-click: rowDoubleClicked_ handles it
        # A single click only selects the row, which the outline view does itself: a row opens and
        # closes with its arrow, and a double-click shows the window or tab. The row is remembered
        # for a double-click, should the rows move before its second click.
        self.item_under_first_click = self.find_clicked_item()

    # Pressing and holding a tab row shows that tab until the button comes up. The short wait
    # tells a hold from a click.

    @objc.python_method
    def row_pressed(self, row):
        self.cancel_peek_timer()
        self.row_press_in_progress = True
        item = self.outline_view.itemAtRow_(row) if row >= 0 else None
        self.item_under_press = item
        if item is None or item.kind != "tab":
            return
        self.peek_timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            SECONDS_TO_HOLD_BEFORE_PEEKING, self, "peekTimerFired:", item, False)
        # Common modes, so it fires while the outline view tracks the held button.
        NSRunLoop.currentRunLoop().addTimer_forMode_(self.peek_timer, NSRunLoopCommonModes)

    def peekTimerFired_(self, timer):
        self.peek_timer = None
        item = timer.userInfo()
        if self.drag_in_progress:
            return
        self.peek_in_progress = True
        self.owner.start_peek(item.entry.session_id)

    @objc.python_method
    def row_released(self):
        self.end_the_hold_and_the_peek_it_showed()
        self.row_press_in_progress = False
        self.apply_held_snapshot()

    @objc.python_method
    def end_the_hold_and_the_peek_it_showed(self):
        """Stops waiting for a press to last long enough to peek, and ends a peek already showing."""
        self.cancel_peek_timer()
        if self.peek_in_progress:
            self.peek_in_progress = False
            self.owner.end_peek()

    @objc.python_method
    def cancel_peek_timer(self):
        if self.peek_timer is not None:
            self.peek_timer.invalidate()
            self.peek_timer = None

    def rowDoubleClicked_(self, sender):
        # The row under the first click, not the one under the pointer now: a sorted list can
        # reorder its rows (a held snapshot is applied when the first click's button comes up),
        # which moves another row under the second click.
        first_click_item, self.item_under_first_click = self.item_under_first_click, None
        self.show_the_row_or_its_tab(first_click_item or self.find_clicked_item())

    @objc.python_method
    def toggle_expansion(self, item):
        """Expands or collapses a row at once, without the outline view's slide animation;
        record_expansion_change keeps the record and redraws."""
        self.finish_rename()
        if self.items_by_key.get(item.key) is not item:
            return  # finishing the rename applied a snapshot without this row
        run_without_animation(lambda: self.outline_view.collapseItem_(item) if self.outline_view.isItemExpanded_(item)
                              else self.outline_view.expandItem_(item))
        self.item_whose_expansion_is_changing = None  # in case a change was announced but not made

    @objc.python_method
    def set_all_expanded(self, expanded):
        """Expands or collapses every monitor and window row, leaving the tab rows open or
        closed as they are. Collapsing keeps the windows collapsed before,
        and collapses those whose rows Hide Idle hides too, also those hidden since they first
        appeared, which have no row item yet, as expanding expands them."""
        self.finish_rename()
        if expanded:
            self.collapsed_item_keys.clear()
        else:
            # Every monitor, also one whose windows Hide Idle all hides, which has no rows below it now.
            self.collapsed_item_keys |= {key for key, item in self.items_by_key.items() if item.kind == "monitor"}
            if self.snapshot is not None:
                self.collapsed_item_keys |= {key for key in list_window_and_tab_item_keys(self.snapshot) if key[0] == "window"}
        # Row by row rather than through reloadData, which would rebuild every row view, in one
        # update, so the outline view lays out its rows once rather than after each window's
        # change.
        def change_every_rows_expansion():
            self.outline_view.beginUpdates()
            try:
                self.apply_expansion_state(self.top_level_items)
            finally:
                self.outline_view.endUpdates()
        run_without_animation(change_every_rows_expansion)
        self.redraw_visible_rows()
        self.on_rows_size_changed()
        self.on_snapshot_expansion_or_selection_changed()

    @objc.python_method
    def is_fully_expanded(self):
        """Whether every monitor and window row with rows below it is expanded (open tab rows don't
        count). A collapsed monitor whose windows all moved away keeps its choice for later but
        hides nothing now."""
        return not any(self.items_by_key[key].child_items for key in self.collapsed_item_keys if key in self.items_by_key)

    @objc.python_method
    def count_window_rows(self):
        """Returns how many window rows the list has, also inside collapsed monitor rows."""
        return sum(item.kind == "window" for item in self.list_all_items())

    @objc.python_method
    def set_tab_rows_open(self, tab_items, is_open):
        """Opens or closes these tab rows at once. Their process rows come or go, so the rows are
        built again (when the click's button comes up, should a snapshot be held while it is down)."""
        self.finish_rename()
        for tab_item in tab_items:
            if is_open:
                self.open_tab_item_keys.add(tab_item.key)
            else:
                self.open_tab_item_keys.discard(tab_item.key)
        self.show_snapshot(self.held_snapshot or self.snapshot)
        self.on_rows_size_changed()  # the dropdown fits its height again

    # ----- renaming in place -----

    @objc.python_method
    def finish_rename(self):
        """Submits an open rename for its own row, as a click elsewhere in the list does. Called
        before rows open or close: AppKit raises an exception when a row whose name is being
        edited is collapsed away, and the list would go on holding back snapshots."""
        if self.rename_in_progress:
            self.outline_view.window().makeFirstResponder_(self.outline_view)

    @objc.python_method
    def begin_rename(self, item):
        self.finish_rename()  # then this row is found again, since finishing can apply a held snapshot
        if item.key not in self.items_by_key:
            return
        item = self.items_by_key[item.key]
        row = self.outline_view.rowForItem_(item)
        row_view = self.outline_view.viewAtColumn_row_makeIfNecessary_(0, row, True) if row >= 0 else None
        if row_view is None:
            return
        self.rename_in_progress = True
        self.item_being_renamed = item
        self.title_before_rename = item.entry.tab_title if item.kind == "tab" else item.entry.title
        name_text_field = row_view.name_text_field
        row_view.look = None  # the field is edited directly, so the row is refilled afterwards
        name_text_field.setStringValue_(self.title_before_rename)
        name_text_field.setEditable_(True)
        name_text_field.setSelectable_(True)
        name_text_field.setDrawsBackground_(True)
        name_text_field.setBezeled_(True)
        row_view.setNeedsLayout_(True)
        window = self.outline_view.window()
        if not window.styleMask() & NSWindowStyleMaskNonactivatingPanel:
            # The dropdown takes typing only while the dashboard is the active app, which it may
            # no longer be (after a peek); otherwise the new name would go to an agent's prompt.
            NSApp.activateIgnoringOtherApps_(True)
        window.makeKeyWindow()
        window.makeFirstResponder_(name_text_field)
        name_text_field.currentEditor().selectAll_(None)
        self.on_rename_took_the_keyboard()

    @objc.python_method
    def cancel_rename(self):
        """Ends an open rename without renaming, as Esc does (the dropdown calls it as it closes,
        and the sidebar when it loses keyboard focus, or the list would keep holding back snapshots)."""
        if self.rename_in_progress:
            self.item_being_renamed = None
            self.outline_view.window().makeFirstResponder_(self.outline_view)

    def control_textView_doCommandBySelector_(self, control, text_view, command_selector):
        # Esc cancels the rename.
        if command_selector == "cancelOperation:":
            self.cancel_rename()
            return True
        return False

    def controlTextDidEndEditing_(self, notification):
        name_text_field = notification.object()
        item = self.item_being_renamed
        new_title = name_text_field.stringValue()
        stripped_title = new_title.strip()
        if stripped_title == self.title_before_rename.strip():
            item = None  # unchanged: don't turn a default name into a fixed title
        elif item is not None and item.kind == "window" and not stripped_title and item.entry.terminal_name == "tmux":
            item = None  # a tmux session has no default name to go back to, so it keeps its name
        name_text_field.setEditable_(False)
        name_text_field.setSelectable_(False)
        name_text_field.setDrawsBackground_(False)
        name_text_field.setBezeled_(False)
        self.rename_in_progress = False
        self.item_being_renamed = None
        if item is not None:
            action_name, id_key, failure_title = (("rename_tab", "tab_id", "The tab couldn't be renamed") if item.kind == "tab"
                                                  else ("rename_window", "window_id", "The window couldn't be renamed"))
            self.owner.submit_action_and_report_failure(
                ActionRequest(action_name, {id_key: item.item_id}, {"new_title": new_title}), failure_title,
                after_failure=self.put_back_the_names_of_the_latest_snapshot)
        name_text_field.superview().look = None
        self.apply_held_snapshot()  # first, so a snapshot held during the rename doesn't bring the old name back
        gets_a_new_name = item is not None and bool(stripped_title)  # an empty one goes back to the default
        if gets_a_new_name and self.held_snapshot is not None:
            # Held again (the rename ended with a click on another row, whose button is still
            # down): it predates the rename, so it gets the new name, or it would bring the old
            # one back on release. It is kept rather than dropped, since the core sends another
            # only when something changes.
            self.held_snapshot = replace_title_in_snapshot(self.held_snapshot, item.kind, item.item_id, stripped_title)
        if gets_a_new_name and self.snapshot is not None:
            # So rows rebuilt from the stored snapshot before the core's next one (a tab row
            # opened, a new sort order) keep the new name; latest_snapshot_from_the_core keeps the
            # old one, which a refused rename puts back.
            self.snapshot = replace_title_in_snapshot(self.snapshot, item.kind, item.item_id, stripped_title)
        renamed_item = self.items_by_key.get(item.key) if gets_a_new_name else None
        if renamed_item is not None:
            # Shown at once; the next snapshot confirms it, and a refused rename puts the old name back.
            renamed_item.entry = (renamed_item.entry._replace(tab_title=stripped_title) if renamed_item.kind == "tab"
                                  else rename_window_entry(renamed_item.entry, stripped_title))
        self.redraw_visible_rows()

    @objc.python_method
    def put_back_the_names_of_the_latest_snapshot(self):
        """Shows the core's latest snapshot again, as the core sent it, after a refused rename:
        the new name shown at once (or written into a held snapshot) would otherwise stay, since
        the core sends a snapshot only when something changes. While a snapshot is held, this
        one is held in its place."""
        if self.latest_snapshot_from_the_core is not None:
            self.show_snapshot(self.latest_snapshot_from_the_core)

    @objc.python_method
    def apply_held_snapshot(self):
        held_snapshot, self.held_snapshot = self.held_snapshot, None
        if held_snapshot is not None:
            self.show_snapshot(held_snapshot)
            self.on_rows_size_changed()  # the dropdown didn't refit while the snapshot was held
        elif self.snapshot is not None:
            self.redraw_visible_rows()

    # ----- right-click menu -----

    def menuWillOpen_(self, menu):
        self.menu_is_open = True  # keeps the sidebar from sliding away under the menu

    def menuDidClose_(self, menu):
        self.menu_is_open = False

    def menuNeedsUpdate_(self, menu):
        menu.removeAllItems()
        menu.setAutoenablesItems_(False)
        item = self.find_clicked_item()
        self.menu_target_item = item
        if item is not None and item.kind == "process":  # only Info and Kill
            # A right-click on one of several selected process rows acts on all of them, as Finder's menus do.
            selected_items = self.list_selected_items()
            self.menu_target_processes = list_sessions_and_processes_of_process_rows(
                selected_items if any(selected_item is item for selected_item in selected_items) else [item])
            info_item = self.add_menu_item(
                menu, "Info", "menuShowProcessInfo:",
                "Shows the process's ID, start time, folder, subprocesses, CPU and memory use, and command line")
            if len(self.menu_target_processes) > 1:
                info_item.setEnabled_(False)
                info_item.setToolTip_("Info shows one process at a time")
            menu.addItem_(NSMenuItem.separatorItem())
            if len(self.menu_target_processes) == 1:
                self.add_menu_item(menu, "Kill", "menuKillProcess:", "Ends this process and any subprocesses that it started")
            else:
                self.add_menu_item(menu, f"Kill {len(self.menu_target_processes)} processes", "menuKillProcess:",
                                   "Ends these processes and any subprocesses that they started")
            return
        selected_items = self.list_selected_items()
        if item is not None and len(selected_items) >= 2 and any(selected_item is item for selected_item in selected_items):
            # A right-click on one of several selected rows; a single row keeps its own menu, selected
            # or not. An "exited" row has no agent left to act on.
            self.menu_target_agent_session_entries = [entry for entry in self.list_agent_session_entries_of_the_selected_rows()
                                                      if entry.status != "exited"]
            self.add_menu_items_for_the_selected_rows(menu, self.menu_target_agent_session_entries,
                                                      any(selected_item.kind == "window" for selected_item in selected_items))
            return
        if item is None or item.kind == "new_window":
            self.add_new_window_menu_items(menu)  # empty space, or the "+" row
            return
        if item.child_items and item.kind in ("monitor", "window"):  # (a tab row opens with its arrow)
            if self.outline_view.isItemExpanded_(item):
                self.add_menu_item(menu, "Collapse", "menuToggleExpansion:", "Hides the rows under this one")
            else:
                self.add_menu_item(menu, "Expand", "menuToggleExpansion:", "Shows the rows under this one")
            menu.addItem_(NSMenuItem.separatorItem())
        if item.kind == "monitor":  # also when Hide Idle hides all of its window rows
            agent_session_entries = self.list_agent_session_entries_below(item)
            self.add_pause_and_resume_menu_items(menu, agent_session_entries)
            # A monitor without windows has nothing to save: no grayed Save item saying the agents ended.
            self.add_save_and_restore_menu_items(menu, agent_session_entries, offers_save=bool(agent_session_entries))
            return
        if item.kind == "window":
            self.add_menu_item(menu, "Show window", "menuFocus:", "Brings this window to the front")
            self.add_menu_item(menu, "Rename", "menuRename:", "Renames this window")
            menu.addItem_(NSMenuItem.separatorItem())
            # A new tab in this window, in the folder choose_selected_agent_session_of_window's agent session runs in.
            for agent_tool_name in self.owner.list_agent_tool_names():
                self.add_menu_item(menu, f"New tab with {agent_tool_name} session…", "menuNewAgentSessionInWindow:",
                                   f"Opens {agent_tool_name} in a new tab of this window, in the folder of the agent in its "
                                   "current tab, or of its first agent when the current tab runs none"
                                   ).setRepresentedObject_(agent_tool_name)
            menu.addItem_(NSMenuItem.separatorItem())
            self.add_pause_and_resume_menu_items(menu, self.list_agent_session_entries_below(item))
            self.add_save_and_restore_menu_items(menu, self.list_agent_session_entries_below(item))
            if item.parent_item is not None and item.entry.can_move_to_another_monitor:  # not a tmux session
                menu.addItem_(NSMenuItem.separatorItem())
                self.add_submenu(menu, "Move to monitor", "menuMoveToMonitor:", [
                    (monitor_item.entry.name or "Monitor", monitor_item.item_id)
                    for monitor_item in self.top_level_items if monitor_item is not item.parent_item],
                    "Moves this window to another monitor")
            menu.addItem_(NSMenuItem.separatorItem())
            self.add_menu_item(menu, "Close window", "menuCloseWindow:", "Closes this window and all of its tabs, ending their agents")
            return
        if item.kind == "tab":
            self.add_menu_item(menu, "Show tab", "menuFocus:", "Brings this tab to the front")
            self.add_menu_item(menu, "Rename", "menuRename:", "Renames this tab")
            duplicate_item = self.add_menu_item(
                menu, "Duplicate this tab", "menuDuplicate:",
                "Opens a copy of this tab right after it: the same agent, continuing a copy of its conversation where the agent can")
            if item.entry.status == "exited":  # the copy would continue its conversation, found through its process
                duplicate_item.setEnabled_(False)
                duplicate_item.setToolTip_("The agent has ended")
            elif not self.owner.find_launch_command(item.entry.agent_tool_name):
                duplicate_item.setEnabled_(False)
                duplicate_item.setToolTip_(f"Settings has no launch command for {item.entry.agent_tool_name}")
            # A tab moves only between windows of its own terminal (an iTerm2 tab can't go into a tmux session):
            # every such window in the snapshot, also one whose row Hide Idle or the search hides, which can take the tab too.
            other_window_entries = [window_entry for monitor_entry in self.snapshot.monitors
                                    for window_entry in self.list_window_entries_of_monitor_in_list_order(monitor_entry)
                                    if window_entry.window_id != item.parent_item.item_id
                                    and window_entry.terminal_name == item.parent_item.entry.terminal_name]
            if other_window_entries:
                self.add_submenu(menu, "Move to window", "menuMoveToWindow:", [
                    (build_window_title_shown_in_the_list(window_entry), window_entry.window_id) for window_entry in other_window_entries],
                    "Moves this tab into another window")
            move_to_new_window_item = self.add_menu_item(menu, "Move to new window", "menuMoveToNewWindow:",
                                                         "Moves this tab into a new window of its own")
            if item.parent_item is not None and item.parent_item.entry.total_tab_count < 2:
                move_to_new_window_item.setEnabled_(False)
                move_to_new_window_item.setToolTip_("This tab is its window's only tab")
            menu.addItem_(NSMenuItem.separatorItem())
            session_info_item = self.add_menu_item(
                menu, "Session info", "menuShowSessionInfo:",
                "Shows the session's name, process ID, age, conversation, CPU and memory use, and command line")
            copy_contact_info_item = self.add_menu_item(
                menu, "Copy contact info", "menuCopyContactInfo:",
                "Copies text to paste into another agent session so that it can message this one")
            if item.entry.status == "exited":
                for menu_item in (session_info_item, copy_contact_info_item):
                    menu_item.setEnabled_(False)
                    menu_item.setToolTip_("The agent has ended")
            elif item.entry.agent_tool_name not in AGENT_TOOL_NAMES_WHOSE_SESSIONS_CAN_TALK_TO_EACH_OTHER:
                copy_contact_info_item.setEnabled_(False)
                copy_contact_info_item.setToolTip_(
                    explain_why_sessions_of_agent_tool_cant_take_messages(item.entry.agent_tool_name or "This agent"))
            self.add_voice_notifications_menu_item(menu, [item.entry])
            menu.addItem_(NSMenuItem.separatorItem())
            self.add_pause_and_resume_menu_items(menu, [item.entry])
            self.add_save_and_restore_menu_items(menu, [item.entry])
            # Typed into the agent only while it waits at its prompt.
            menu.addItem_(NSMenuItem.separatorItem())
            for command in SLASH_COMMANDS_IN_THE_TAB_MENU:
                command_item = self.add_menu_item(menu, command, "menuSendSlashCommand:",
                                                  f"Types {command} into the agent, which {WHAT_EACH_SLASH_COMMAND_DOES[command]}")
                command_item.setRepresentedObject_(command)
                if item.entry.status == "exited":
                    command_item.setEnabled_(False)
                    command_item.setToolTip_("The agent has ended")
                elif command not in item.entry.slash_commands:
                    command_item.setEnabled_(False)
                    # As the menu of several rows says it.
                    command_item.setToolTip_(explain_why_slash_command_cant_be_typed(
                        command, [item.entry.agent_tool_name or "this agent"]))
                elif item.entry.status not in STATES_OF_AN_AGENT_THAT_TAKES_TEXT_AT_ITS_PROMPT:
                    command_item.setEnabled_(False)
                    # With the state as the row names it ("thinking", not "working").
                    shown_state = build_agent_session_row_text_parts(item.entry, [], time.time()).state_text
                    command_item.setToolTip_(f"Only available when the agent waits at its prompt (it is currently {shown_state})")
            kill_item = self.add_menu_item(menu, "Kill session", "menuKillSession:",
                                           "Ends the agent's process; the tab stays open with its shell")
            if item.entry.status == "exited":
                kill_item.setEnabled_(False)
                kill_item.setToolTip_("The agent has ended")

    @objc.python_method
    def list_agent_session_entries_below(self, item):
        """Returns the agent sessions in a window row, or in all windows of a monitor row (also
        those whose rows Hide Idle hides)."""
        if item.kind == "window":
            return list(item.entry.agent_sessions)
        return [entry for window_entry in item.entry.windows for entry in window_entry.agent_sessions]

    @objc.python_method
    def list_agent_session_entries(self):
        """Returns every agent session in the list, those whose rows Hide Idle hides too (the hooks note names their agent tools)."""
        return [entry for _, _, entry in iterate_agent_session_entries(self.snapshot)] if self.snapshot else []

    @objc.python_method
    def add_pause_and_resume_menu_items(self, menu, agent_session_entries):
        """Adds "Pause session" for those of the agent sessions that run and "Resume session" for
        those that are paused, with the count when the row holds several ("Pause 3 sessions")."""
        sessions_to_pause, sessions_to_resume = split_agent_sessions_into_pausable_and_resumable(agent_session_entries)
        for verb, entries, action_name, tool_tip_for_one, tool_tip_for_several in (
                ("Pause", sessions_to_pause, "menuPauseSessions:",
                 "Pauses the agent process, its shell and any subprocesses that they started (a STOP signal)",
                 "Pauses the agent processes, their shells and any subprocesses that they started (a STOP signal)"),
                ("Resume", sessions_to_resume, "menuResumeSessions:",
                 "Resumes the paused agent process (a CONT signal); "
                 "an agent suspended with Ctrl+Z is resumed by typing fg in its tab instead",
                 "Resumes the paused agent processes (a CONT signal); "
                 "those suspended with Ctrl+Z are resumed by typing fg in their tabs instead")):
            if not entries:
                continue
            title = f"{verb} session" if len(agent_session_entries) == 1 else f"{verb} {describe_session_count(len(entries))}"
            self.add_menu_item(menu, title, action_name, tool_tip_for_one if len(entries) == 1 else tool_tip_for_several
                               ).setRepresentedObject_([entry.session_id for entry in entries])

    @objc.python_method
    def add_save_menu_item(self, menu, agent_session_entries):
        """Adds "Save session" for one agent session, or, for several (a window or monitor row, or
        several selected rows), "Save 3 sessions" with the count of those
        it saves, as Pause counts those it pauses: it saves the conversations of those of the agent
        sessions whose agent runs a tool that can resume one, for "Restore sessions…". Grayed out
        as "Save sessions", saying why, when none of them can be saved."""
        sessions_to_save = list_agent_sessions_that_can_be_saved(agent_session_entries)
        title = ("Save session" if len(agent_session_entries) == 1
                 else f"Save {describe_session_count(len(sessions_to_save))}" if sessions_to_save else "Save sessions")
        save_item = self.add_menu_item(menu, title, "menuSaveSessions:",
                                       "Saves the conversation so that Restore sessions… can continue it later"
                                       if len(sessions_to_save) == 1 else
                                       "Saves the conversations so that Restore sessions… can continue them later")
        save_item.setRepresentedObject_([entry.session_id for entry in sessions_to_save])
        save_item.setEnabled_(bool(sessions_to_save))
        what_isnt_saved = explain_which_agent_sessions_cant_be_saved(agent_session_entries, sessions_to_save)
        if what_isnt_saved:
            save_item.setToolTip_(what_isnt_saved)

    def menuSaveSessions_(self, sender):
        self.owner.save_agent_sessions(list(sender.representedObject()))

    @objc.python_method
    def add_save_and_restore_menu_items(self, menu, agent_session_entries, offers_save=True):
        """Adds the Save section of a row's menu: after a separator,
        the Save item (add_save_menu_item) unless offers_save is false, then "Restore sessions…",
        which opens the Saved sessions window as the menu bar icon's menu does. It is grayed out
        while nothing is saved (the menu bar icon's menu leaves it out then)."""
        if menu.numberOfItems() and not menu.itemAtIndex_(menu.numberOfItems() - 1).isSeparatorItem():
            # None at the top of the menu, and not a second one when Pause and Resume added nothing.
            menu.addItem_(NSMenuItem.separatorItem())
        if offers_save:
            self.add_save_menu_item(menu, agent_session_entries)
        restore_item = self.add_menu_item(menu, "Restore sessions…", "menuRestoreSessions:",
                                          RESTORE_SESSIONS_TOOL_TIP)
        if not self.owner.has_saved_agent_sessions():
            restore_item.setEnabled_(False)
            restore_item.setToolTip_(NO_SESSIONS_ARE_SAVED_TOOL_TIP)

    def menuRestoreSessions_(self, sender):
        self.owner.open_saved_sessions_window()

    @objc.python_method
    def add_menu_items_for_the_selected_rows(self, menu, agent_session_entries, a_window_row_is_selected):
        """The menu of two or more selected rows, acting on their agent sessions: Pause and Resume; Save and
        Restore sessions…; /compact, /clear and Kill; Talk to each other…; and last, Enable or
        Disable voice notifications, unless every selected row's agent has exited.

        Kill says how many sessions only when a window row is selected, since that row stands for
        all of its window's tabs, hidden idle ones too; for tab rows alone the selection shows it."""
        self.add_pause_and_resume_menu_items(menu, agent_session_entries)
        self.add_save_and_restore_menu_items(menu, agent_session_entries)
        menu.addItem_(NSMenuItem.separatorItem())
        for command in SLASH_COMMANDS_IN_THE_TAB_MENU:
            agent_sessions_that_take_it = list_agent_sessions_that_take_slash_command(agent_session_entries, command)
            what_the_command_does = f"Types {command} into each selected agent, which {WHAT_EACH_SLASH_COMMAND_DOES[command]}"
            command_item = self.add_menu_item(
                menu, f"{command} {describe_session_count(len(agent_sessions_that_take_it))}" if agent_sessions_that_take_it else command,
                "menuSendSlashCommandToSelectedSessions:", what_the_command_does)
            command_item.setRepresentedObject_(command)
            agent_tool_names_that_dont_take_it = sorted({entry.agent_tool_name or "these agents" for entry in agent_session_entries
                                                         if command not in entry.slash_commands})
            if not agent_sessions_that_take_it:
                command_item.setEnabled_(False)
                command_item.setToolTip_(AGENTS_HAVE_ENDED_TOOL_TIP if not agent_session_entries
                                         else "Only available after the paused sessions are resumed"
                                         if any(command in entry.slash_commands for entry in agent_session_entries)
                                         else explain_why_slash_command_cant_be_typed(command, agent_tool_names_that_dont_take_it))
                continue
            # After what the command does, why some of the selected sessions don't get it: their tool
            # doesn't take this command, or it does and they are paused.
            tool_tip_lines = [what_the_command_does]
            if agent_tool_names_that_dont_take_it:
                tool_tip_lines.append(explain_why_slash_command_cant_be_typed(command, agent_tool_names_that_dont_take_it))
            if any(command in entry.slash_commands and entry.status == "paused" for entry in agent_session_entries):
                tool_tip_lines.append("A paused session is left out: nothing can be typed into it until it is resumed")
            if any(entry.status not in STATES_OF_AN_AGENT_THAT_TAKES_TEXT_AT_ITS_PROMPT for entry in agent_sessions_that_take_it):
                tool_tip_lines.append("A session in the middle of a turn will get this command when the turn ends")
            command_item.setToolTip_("\n".join(tool_tip_lines))
        kill_item = self.add_menu_item(menu, f"Kill {describe_session_count(len(agent_session_entries))}" if a_window_row_is_selected
                                       else "Kill sessions", "menuKillSelectedSessions:",
                                       "Ends the selected agents' processes; their tabs stay open with their shells")
        if not agent_session_entries:  # every selected row has exited
            kill_item.setEnabled_(False)
            kill_item.setToolTip_(AGENTS_HAVE_ENDED_TOOL_TIP)
        menu.addItem_(NSMenuItem.separatorItem())
        agent_tool_names_that_can_talk = " or ".join(sorted(AGENT_TOOL_NAMES_WHOSE_SESSIONS_CAN_TALK_TO_EACH_OTHER))
        talk_item = self.add_menu_item(menu, "Talk to each other…", "menuTalkToEachOther:",
                                       f"Sends each selected {agent_tool_names_that_can_talk} session your note "
                                       "and how to message the others")
        if len(self.list_agent_sessions_that_can_talk_to_each_other(agent_session_entries)) < 2:
            talk_item.setEnabled_(False)
            talk_item.setToolTip_(f"Select two or more {agent_tool_names_that_can_talk} "
                                  f"sessions to send a 'Talk to each other...' message.")
        if agent_session_entries:
            menu.addItem_(NSMenuItem.separatorItem())
            self.add_voice_notifications_menu_item(menu, agent_session_entries)

    @objc.python_method
    def add_voice_notifications_menu_item(self, menu, agent_session_entries):
        """Adds "Enable voice notifications" when one of the agent sessions has them off, else
        "Disable voice notifications" (voice_notifications.menu_item_turns_voice_notifications_on),
        for these sessions' tabs, whatever the settings' Voice notifications choice
        (voice_notifications.change_voice_notifications_of_tabs)."""
        tab_identities = [entry.tab_identity for entry in agent_session_entries]
        turns_them_on = menu_item_turns_voice_notifications_on(self.voice_notification_settings, tab_identities)
        self.add_menu_item(menu, "Enable voice notifications" if turns_them_on else "Disable voice notifications",
                           "menuChangeVoiceNotifications:", VOICE_NOTIFICATIONS_MENU_ITEM_TOOL_TIPS[turns_them_on]
                           ).setRepresentedObject_([tab_identities, turns_them_on])

    def menuChangeVoiceNotifications_(self, sender):
        tab_identities, turns_them_on = sender.representedObject()
        self.owner.change_voice_notifications_of_tabs(list(tab_identities), bool(turns_them_on))

    @objc.python_method
    def list_agent_sessions_that_can_talk_to_each_other(self, agent_session_entries):
        """Returns the agent sessions of tools whose sessions other sessions can send messages to."""
        return [entry for entry in agent_session_entries
                if entry.agent_tool_name in AGENT_TOOL_NAMES_WHOSE_SESSIONS_CAN_TALK_TO_EACH_OTHER]

    def menuTalkToEachOther_(self, sender):
        agent_session_entries = self.list_agent_sessions_that_can_talk_to_each_other(self.menu_target_agent_session_entries)
        left_out_agent_session_entries = [entry for entry in self.menu_target_agent_session_entries
                                          if entry not in agent_session_entries]
        note_and_recipients = self.owner.ask_for_note_asking_agent_sessions_to_talk_to_each_other(
            agent_session_entries, left_out_agent_session_entries)
        if note_and_recipients is None:
            return
        note, recipient_entries = note_and_recipients
        # Every one of them is in the message the recipients get; only the recipients get it.
        self.owner.submit_action_and_report_failure(
            ActionRequest("ask_agent_sessions_to_talk_to_each_other",
                          {"session_ids": [entry.session_id for entry in agent_session_entries]},
                          {"note": note, "recipient_session_ids": [entry.session_id for entry in recipient_entries]}),
            "Not every session got the message")

    def menuSendSlashCommandToSelectedSessions_(self, sender):
        command = sender.representedObject()
        agent_session_entries = list_agent_sessions_that_take_slash_command(self.menu_target_agent_session_entries, command)
        if command == COMMAND_THAT_STARTS_A_NEW_CONVERSATION and not self.owner.ask_for_confirmation(
                f"Are you sure you want to /clear the {describe_session_count(len(agent_session_entries))} "
                f"({list_tab_titles_for_alert(agent_session_entries)})?",  # as the one-tab question
                "clear"):
            return
        self.owner.submit_action_and_report_failure(
            ActionRequest("send_slash_command_to_agent_sessions",
                          {"session_ids": [entry.session_id for entry in agent_session_entries]}, {"command": command}),
            f"{command} wasn't sent to every session")

    def menuKillSelectedSessions_(self, sender):
        self.kill_agent_sessions(self.menu_target_agent_session_entries, "kill")

    @objc.python_method
    def kill_agent_sessions(self, agent_session_entries, confirmation_action_name):
        """Ends the agent processes of these sessions once the user says yes (or chose to be
        asked no more under confirmation_action_name)."""
        if self.owner.ask_for_confirmation(
                f"Kill ends the agent processes of {describe_session_count(len(agent_session_entries))} "
                f"({list_tab_titles_for_alert(agent_session_entries)}) at once, with whatever they were doing; "
                "their tabs stay open with their shells.", confirmation_action_name):
            self.owner.submit_action_and_report_failure(
                ActionRequest("end_agent_processes", {"session_ids": [entry.session_id for entry in agent_session_entries]}),
                "Not every session was ended")

    def menuPauseSessions_(self, sender):
        self.pause_or_resume_agent_sessions(list(sender.representedObject()), pause=True)

    def menuResumeSessions_(self, sender):
        self.pause_or_resume_agent_sessions(list(sender.representedObject()), pause=False)

    @objc.python_method
    def pause_or_resume_agent_sessions(self, session_ids, pause):
        """Asks the core to pause or resume these agent sessions; an alert names those that failed and why."""
        # A pause that stopped the agent can still fail for processes below it run with sudo.
        what_failed = "Not everything was paused" if pause else (
            "The session wasn't resumed" if len(session_ids) == 1 else "Not every session was resumed")
        self.owner.submit_action_and_report_failure(
            ActionRequest("pause_agent_sessions" if pause else "resume_agent_sessions", {"session_ids": session_ids}),
            what_failed)

    @objc.python_method
    def add_new_window_menu_items(self, menu):
        """Adds "New Claude Code window" and the like, one per agent tool the settings include:
        each starts that tool in a new window of the first terminal that runs (iTerm2, else a new
        tmux session; DashboardCore.choose_terminal_backend_for_a_new_window), in the folder the
        owner chooses (snapshot_data_classes.choose_folder_for_new_agent_window), which the tooltip names."""
        for agent_tool_name in self.owner.list_agent_tool_names():
            self.add_menu_item(menu, f"New {agent_tool_name} window", "menuNewWindowWithAgentSession:",
                               f"Opens {agent_tool_name} in a new window, in the folder of the tab in front, else of the "
                               "tab used most recently within a day, else your home folder"
                               ).setRepresentedObject_(agent_tool_name)

    def newWindowButtonClicked_(self, sender):
        menu = NSMenu.alloc().initWithTitle_("")
        self.add_new_window_menu_items(menu)
        menu.popUpMenuPositioningItem_atLocation_inView_(None, (0, sender.frame().size.height), sender)

    @objc.python_method
    def add_menu_item(self, menu, title, action_name, tool_tip=None):
        """Adds an item sending action_name, with tool_tip, a short summary of what it does, as its
        mouse-over help (a grayed-out item's caller replaces it with why), and returns it."""
        return add_menu_item_that_sends_action_to_target(menu, title, action_name, self, tool_tip)

    @objc.python_method
    def add_submenu(self, menu, title, action_name, titles_and_represented_objects, tool_tip):
        """Adds an item titled title, with tool_tip as its mouse-over help, whose submenu has one
        item per (title, represented object), each sending action_name."""
        submenu = NSMenu.alloc().initWithTitle_(title)
        for item_title, represented_object in titles_and_represented_objects:
            self.add_menu_item(submenu, item_title, action_name).setRepresentedObject_(represented_object)
        submenu_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, None, "")
        submenu_item.setToolTip_(tool_tip)
        submenu_item.setSubmenu_(submenu)
        menu.addItem_(submenu_item)

    @objc.python_method
    def choose_selected_agent_session_of_window(self, window_item):
        """Returns the agent session in the window's selected tab, else the window's first one."""
        agent_session_entries = window_item.entry.agent_sessions
        return next((entry for entry in agent_session_entries if entry.tab_id == window_item.entry.selected_tab_id),
                    agent_session_entries[0])

    def menuFocus_(self, sender):
        self.show_item(self.menu_target_item)

    @objc.python_method
    def show_item(self, item):
        """Brings a tab to the front, or a window with the tab it already shows (even one without an
        agent). Once it is in front, the owner is told (on_tab_focused: the dropdown closes) and the
        search is emptied, since it found what it was for, unless the search box holds another text
        by then. A failure is shown in an alert (a tmux session no terminal shows, say, whose
        result says how to attach one) and leaves the list and its search as they are, to choose
        another row from."""
        self.return_in_the_search_box_waits_for_its_rows = False  # this row was chosen since: one Return shows one row
        search_text_when_asked = self.search_box_search.text

        def note_that_the_item_is_in_front(action_result):
            self.on_tab_focused()
            if self.search_box_search.text and self.search_box_search.text == search_text_when_asked:
                self.clear_the_search()
        if item.kind == "tab":
            self.owner.submit_action_and_report_failure(ActionRequest("focus_agent_session", {"session_id": item.entry.session_id}),
                                                        "The tab couldn't be shown", after_success=note_that_the_item_is_in_front)
        else:
            self.owner.submit_action_and_report_failure(ActionRequest("focus_window", {"window_id": item.item_id}),
                                                        "The window couldn't be shown", after_success=note_that_the_item_is_in_front)

    def menuNewAgentSessionInWindow_(self, sender):
        window_item = self.menu_target_item
        folder = self.choose_selected_agent_session_of_window(window_item).working_folder
        self.owner.start_agent_session_from_menu(window_item.item_id, folder, sender.representedObject())

    def menuNewWindowWithAgentSession_(self, sender):
        self.owner.start_agent_session_from_menu(None, None, sender.representedObject())

    def menuMoveToMonitor_(self, sender):
        self.submit_action(ActionRequest("move_window_to_monitor", {"window_id": self.menu_target_item.item_id},
                                         {"monitor_id": sender.representedObject()}))

    def menuToggleExpansion_(self, sender):
        self.toggle_expansion(self.menu_target_item)

    def menuSendSlashCommand_(self, sender):
        tab_item, command = self.menu_target_item, sender.representedObject()
        if command == COMMAND_THAT_STARTS_A_NEW_CONVERSATION and not self.owner.ask_for_confirmation(
                f'Are you sure you want to /clear the "{tab_item.entry.tab_title}" session?',
                "clear"):
            return
        self.owner.submit_action_and_report_failure(
            ActionRequest("send_slash_command", {"session_id": tab_item.entry.session_id}, {"command": command}),
            f"{command} wasn't sent")

    def menuKillSession_(self, sender):
        self.kill_agent_session(self.menu_target_item.entry, "kill")

    @objc.python_method
    def kill_agent_session(self, tab_entry, confirmation_action_name):
        """Ends a tab's agent process once the user says yes (or chose to be asked no more under confirmation_action_name)."""
        if self.owner.ask_for_confirmation(
                f'Kill session ends the {tab_entry.agent_tool_name} process in "{tab_entry.tab_title}" at once, '
                "with whatever it was doing; the tab stays open with its shell.", confirmation_action_name):
            self.owner.submit_action_and_report_failure(
                ActionRequest("end_agent_process", {"session_id": tab_entry.session_id}), "The session wasn't ended")

    def menuShowSessionInfo_(self, sender):
        self.owner.show_agent_session_info(self.menu_target_item.entry)

    def menuCopyContactInfo_(self, sender):
        self.owner.copy_contact_info(self.menu_target_item.entry.session_id)

    def menuShowProcessInfo_(self, sender):
        session_id, child_process_entry = self.menu_target_processes[0]  # the row clicked: Info is off for several
        self.owner.show_process_info(session_id, child_process_entry.process_id)

    def menuKillProcess_(self, sender):
        self.kill_processes(self.menu_target_processes, "kill_process")

    @objc.python_method
    def kill_processes(self, sessions_and_processes, confirmation_action_name):
        """Ends these processes, and every process each started, once the user says yes (or chose
        to be asked no more under confirmation_action_name).

        Args:
            sessions_and_processes: [(session ID, ChildProcessEntry)]
                (list_sessions_and_processes_of_process_rows), read before any menu or alert shows.
        """
        if len(sessions_and_processes) == 1:
            child_process_entry = sessions_and_processes[0][1]
            what_ends = (f'"{shorten_command_for_alert(child_process_entry.command_text)}" (process '
                         f"{child_process_entry.process_id}) and every process it started")
        else:
            what_ends = (f"{len(sessions_and_processes)} processes ("
                         + ", ".join(f'"{shorten_command_for_alert(child_process_entry.command_text)}"'
                                     for _, child_process_entry in sessions_and_processes)
                         + ") and every process they started")
        if not self.owner.ask_for_confirmation(f"Kill ends {what_ends} at once, with whatever they were doing.",
                                               confirmation_action_name):
            return
        # A Kill that ended the process can still fail for processes below it run with sudo.
        for session_id, child_process_entry in sessions_and_processes:  # the core refuses those that have ended
            self.owner.submit_action_and_report_failure(
                ActionRequest("end_child_process", {"session_id": session_id}, {"process_id": child_process_entry.process_id}),
                "Not everything was ended")

    def menuCloseWindow_(self, sender):
        window_item = self.menu_target_item
        if self.owner.confirm_closing_window(window_item.entry):
            self.submit_action(ActionRequest("close_window", {"window_id": window_item.item_id}))

    def menuRename_(self, sender):
        self.begin_rename(self.menu_target_item)

    def menuMoveToWindow_(self, sender):
        self.submit_action(ActionRequest("move_tab", {"tab_id": self.menu_target_item.item_id},
                                         {"target_window_id": sender.representedObject(), "drop_before_tab_id": None}))

    def menuMoveToNewWindow_(self, sender):
        self.submit_action(ActionRequest("move_tab_to_new_window", {"tab_id": self.menu_target_item.item_id}))

    def menuDuplicate_(self, sender):
        tab_entry = self.menu_target_item.entry
        self.owner.duplicate_agent_session(tab_entry.tab_id, tab_entry.working_folder, tab_entry.agent_tool_name)

    # ----- drag and drop -----

    def outlineView_pasteboardWriterForItem_(self, outline_view, item):
        # Dragging one of several selected rows would drag them all; only the row under the
        # pointer moves (None leaves a row out of the drag).
        if item.kind not in ("tab", "window") or item is not self.item_under_press:
            return None
        pasteboard_item = NSPasteboardItem.alloc().init()
        pasteboard_item.setString_forType_(item.item_id, TAB_DRAG_TYPE if item.kind == "tab" else WINDOW_DRAG_TYPE)
        return pasteboard_item

    def outlineView_draggingSession_willBeginAtPoint_forItems_(self, outline_view, session, point, items):
        self.drag_in_progress = True
        self.dragged_item = items[0] if items else None
        # A drag, not a hold; it may begin after the hold has already shown the tab.
        self.end_the_hold_and_the_peek_it_showed()
        self.owner.row_drag_began_or_ended()

    def outlineView_draggingSession_endedAtPoint_operation_(self, outline_view, session, point, operation):
        self.drag_in_progress = False
        self.dragged_item = None
        self.owner.row_drag_began_or_ended()
        self.apply_held_snapshot()

    def outlineView_validateDrop_proposedItem_proposedChildIndex_(self, outline_view, drag_info, proposed_item, child_index):
        dragged_item = self.dragged_item
        if dragged_item is None:
            return NSDragOperationNone
        if proposed_item is not None and proposed_item.kind == "process":
            proposed_item, child_index = proposed_item.parent_item, -1  # a drop on a process row is one on its tab row
        if dragged_item.kind == "tab":
            # The window the tab would go into: the one it is dropped on, or that of the tab it is dropped on.
            window_item = proposed_item.parent_item if proposed_item is not None and proposed_item.kind == "tab" else proposed_item
            if window_item is None or window_item.kind != "window":
                return NSDragOperationNone
            # A tab moves only between windows of its own terminal (an iTerm2 tab can't go into a tmux session).
            if window_item.entry.terminal_name != dragged_item.parent_item.entry.terminal_name:
                return NSDragOperationNone
            if self.list_sort_order != "manual":
                # Sorted rows aren't in iTerm2's tab order, so a tab can only go to the end of another window.
                if window_item is dragged_item.parent_item:
                    return NSDragOperationNone
                outline_view.setDropItem_dropChildIndex_(window_item, -1)
                return NSDragOperationMove
            # Tabs drop between the tabs of a window: retarget drops on a tab to its window.
            if proposed_item.kind == "tab":
                outline_view.setDropItem_dropChildIndex_(window_item, window_item.child_items.index(proposed_item))
            elif child_index < 0:
                outline_view.setDropItem_dropChildIndex_(window_item, len(window_item.child_items))
            return NSDragOperationMove
        # Windows reorder among the windows of the same group, in the manual order only...
        parent_item = dragged_item.parent_item
        if self.list_sort_order == "manual":
            if proposed_item is parent_item and child_index >= 0:
                return NSDragOperationMove
            if proposed_item is not None and proposed_item.kind == "window" and proposed_item.parent_item is parent_item:
                sibling_items = parent_item.child_items if parent_item is not None else self.top_level_items
                outline_view.setDropItem_dropChildIndex_(parent_item, sibling_items.index(proposed_item))
                return NSDragOperationMove
        # ...or move to another monitor when dropped into that monitor's group (not a tmux session,
        # which has no window of its own).
        if not dragged_item.entry.can_move_to_another_monitor:
            return NSDragOperationNone
        target_monitor_item = None
        if proposed_item is not None and proposed_item.kind == "monitor":
            target_monitor_item = proposed_item
        elif proposed_item is not None and proposed_item.kind in ("window", "tab"):
            target_monitor_item = proposed_item.parent_item if proposed_item.kind == "window" else proposed_item.parent_item.parent_item
        if target_monitor_item is not None and target_monitor_item is not parent_item:
            outline_view.setDropItem_dropChildIndex_(target_monitor_item, -1)
            return NSDragOperationMove
        return NSDragOperationNone

    def outlineView_acceptDrop_item_childIndex_(self, outline_view, drag_info, target_item, child_index):
        dragged_item = self.dragged_item
        if dragged_item is None:
            return False
        if dragged_item.kind == "tab":
            dropped_back_where_it_was, drop_before_tab_id = find_item_id_to_drop_before(
                target_item.child_items, dragged_item, child_index)
            if dropped_back_where_it_was:
                return True  # moving it would shift the hidden tabs around it
            self.submit_action(ActionRequest("move_tab", {"tab_id": dragged_item.item_id},
                                             {"target_window_id": target_item.item_id,
                                              "drop_before_tab_id": drop_before_tab_id}))
            return True
        if target_item is not None and target_item.kind == "monitor" and target_item is not dragged_item.parent_item:
            self.submit_action(ActionRequest("move_window_to_monitor", {"window_id": dragged_item.item_id},
                                             {"monitor_id": target_item.item_id}))
            return True
        sibling_items = target_item.child_items if target_item is not None else self.top_level_items
        # At the top level AppKit also counts the "+" row, which isn't one of the windows: a drop below it is one after the last window.
        dropped_back_where_it_was, drop_before_window_id = find_item_id_to_drop_before(
            sibling_items, dragged_item, min(child_index, len(sibling_items)))
        if dropped_back_where_it_was:
            return True  # moving it would put it past the hidden windows after it
        self.submit_action(ActionRequest("reorder_window_list", {"window_id": dragged_item.item_id},
                                         {"drop_before_window_id": drop_before_window_id}))
        return True
