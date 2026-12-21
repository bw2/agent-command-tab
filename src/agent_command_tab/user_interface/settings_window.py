"""The settings window. Every change applies at once and is saved (see settings_store)."""

import collections

import objc
from AppKit import (NSApp, NSAttributedString, NSBackingStoreBuffered, NSBezierPath, NSBox, NSBoxCustom, NSBoxSeparator, NSButton,
                    NSColor, NSControlSizeMini, NSControlSizeSmall, NSEventModifierFlagCommand, NSEventModifierFlagControl,
                    NSDownArrowFunctionKey, NSEventModifierFlagOption, NSEventTypeKeyDown, NSFont, NSFontAttributeName,
                    NSForegroundColorAttributeName, NSInsetRect, NSLineBreakByTruncatingTail, NSMakeRect,
                    NSMutableAttributedString, NSMutableParagraphStyle, NSNoTitle, NSParagraphStyleAttributeName,
                    NSPopUpButton, NSScreen, NSScrollView, NSSwitch, NSText, NSTextField, NSUpArrowFunctionKey, NSView,
                    NSViewMinXMargin, NSViewWidthSizable,
                    NSWindow, NSWindowOcclusionStateVisible, NSWindowStyleMaskClosable,
                    NSWindowStyleMaskResizable, NSWindowStyleMaskTitled, NSWorkspace)
from Foundation import NSURL
from PyObjCTools import AppHelper

from agent_command_tab.kokoro_speech import KOKORO_ENGLISH_VOICE_NAMES, describe_kokoro_voice
from agent_command_tab.settings_store import (LIST_COLUMNS, MACOS_SYSTEM_VOICE_CHOICE, SMALLEST_WINDOW_SIZES,
                                              is_valid_setting_value, replace_agent_tool_field)
from agent_command_tab.start_with_iterm2 import START_WITH_ITERM2_SETTING_TITLE
from agent_command_tab.user_interface.agent_session_outline_view import COLUMN_DESCRIPTIONS, COLUMN_TITLES, ESCAPE_CHARACTER
from agent_command_tab.user_interface.control_helpers import add_popup_choices, read_popup_choice, select_popup_choice
from agent_command_tab.user_interface.named_colors import make_light_and_dark_mode_color_maker
from agent_command_tab.user_interface.screen_layout import (WindowFrameSavingController,
                                                            place_window_at_saved_frame_or_center,
                                                            read_monitors_from_screens)
from agent_command_tab.user_interface.sidebar_placement import (describe_sidebar_placement_fallback,
                                                                find_outer_screen_edges)

WINDOW_WIDTH = SMALLEST_WINDOW_SIZES["settings_window_frame"][0]  # the rows' layout width; the window only gets wider
# The look of macOS's System Settings: each section's rows in a rounded box under its title, each row's label at the left and its control at the right, thin lines between rows.
SIDE_MARGIN = 20  # from the window's sides to the boxes
TOP_MARGIN = 16  # above the first section's title
SECTION_TITLE_HEIGHT = 18
GAP_BELOW_SECTION_TITLE = 6
GAP_BETWEEN_SECTIONS = 20  # from a box, or the note under it, to the next section's title
# Below the last box, down to the window's bottom edge (27 below the last control).
ROOM_BELOW_THE_LAST_SECTION = 20
ROW_HEIGHT = 36
ROW_PADDING = 10  # from a box's sides to the labels and controls in it
INDENT_OF_A_ROW_THAT_CONTINUES_THE_ONE_ABOVE = 16  # a harness's command, under the harness's name
GAP_BEFORE_UNITS = 6  # between a control and its units ("points")
# Between "Command" and a harness's command field, which starts right after it, and at least this
# much between a column's description and its switch (a longer description is cut short with "…").
SMALLEST_GAP_BETWEEN_A_LABEL_AND_ITS_CONTROL = 10
BOX_CORNER_RADIUS = 8
MINI_SWITCH_SIZE = (26, 15)  # what a mini NSSwitch draws (checked on macOS 27)
# The keys that work the focused control: Space and Return turn a switch
# on or off and press a button; they and the up and down arrows open a pop-up's menu.
KEYS_THAT_PRESS_A_CONTROL = frozenset({" ", "\r"})
KEYS_THAT_OPEN_A_POP_UP = KEYS_THAT_PRESS_A_CONTROL | {NSUpArrowFunctionKey, NSDownArrowFunctionKey}
NOTE_HEIGHT = 30  # the sidebar's placement note under its box: two lines of small text
# A box's fill and border: a little darker than the window in light mode, a little lighter in dark mode.
make_section_box_fill_color = make_light_and_dark_mode_color_maker(
    lambda: NSColor.colorWithSRGBRed_green_blue_alpha_(0, 0, 0, 0.03), lambda: NSColor.colorWithSRGBRed_green_blue_alpha_(1, 1, 1, 0.04))
make_section_box_border_color = make_light_and_dark_mode_color_maker(
    lambda: NSColor.colorWithSRGBRed_green_blue_alpha_(0, 0, 0, 0.08), lambda: NSColor.colorWithSRGBRed_green_blue_alpha_(1, 1, 1, 0.08))
# The titles of the choices in settings_store (SHOW_AS_CHOICES, GLOBAL_SHORTCUT_CHOICES,
# APPEARANCE_CHOICES, SIDEBAR_MODES, SIDEBAR_EDGES), and the columns of LIST_COLUMNS in the
# settings' order; setting_choice_titles_tests checks that each table names every choice.
SHOW_AS_TITLES = {"popup": "Popup", "sidebar": "Sidebar", "window": "Window"}
GLOBAL_SHORTCUT_TITLES = {"shift_command_tab": "Shift-Command-Tab", "command_fn_tab": "Command-Fn-Tab", "off": "Off"}
APPEARANCE_TITLES = {"auto": "Auto", "dark": "Dark", "light": "Light"}
VOICE_NOTIFICATIONS_TITLES = {"off": "Off", "selected_sessions": "Selected sessions", "all_sessions": "All sessions"}
VOICE_OF_VOICE_NOTIFICATIONS_TITLES = dict({voice_name: describe_kokoro_voice(voice_name) for voice_name in KOKORO_ENGLISH_VOICE_NAMES},
                                           **{MACOS_SYSTEM_VOICE_CHOICE: "macOS system voice"})
# System Settings > Privacy & Security > Accessibility, which the global shortcut's key filter needs.
ACCESSIBILITY_SETTINGS_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
SIDEBAR_MODE_TITLES = {
    "auto_hide": "Auto-hide",
    "floating": "Always: Above other windows",
    "docked": "Always: Resize iTerm2 windows",
}
SIDEBAR_EDGE_TITLES = {"right": "Right", "left": "Left"}
# The tab rows' information columns, in the order the Columns section lists them (memory before
# CPU, unlike LIST_COLUMNS). Each is labeled with the title over its column in the list (COLUMN_TITLES),
# then, in a lighter color, what the column shows (COLUMN_DESCRIPTIONS, as SettingsRow's description).
LIST_COLUMN_NAMES_IN_SETTINGS_ORDER = ["state", "context_tokens", "created_time", "existence_duration",
                                       "time_since_last_message", "memory_usage", "cpu_usage"]
# One row in a section's box: its label at the left, its control at the right, and the units after the
# control. A row that continues the one above it (a harness's command; the accessibility button under
# the shortcut) has no line above it, and its label is indented. A control that fills the row after
# its label (a harness's command field) starts SMALLEST_GAP_BETWEEN_A_LABEL_AND_ITS_CONTROL
# after the label and ends where the other controls end, so it widens with the window. A
# description follows the label and a colon in a lighter color (build_label_text_with_description).
SettingsRow = collections.namedtuple("SettingsRow", ["label", "control", "units", "continues_the_row_above",
                                                     "control_fills_the_row_after_its_label", "description"],
                                     defaults=[None, False, False, None])
# A titled section of the window: its rows in a rounded box under its title,
# and, for the sidebar, a note in small text under the box, which takes no room while it is empty.
SettingsSection = collections.namedtuple("SettingsSection", ["title", "rows", "note_field"], defaults=[None])


class FlippedView(NSView):
    """A view whose y grows downward, so rows laid out from its top stay at the top of a scroll view."""

    def isFlipped(self):
        return True


class LaunchCommandField(NSTextField):
    """A launch command's field, outlined in red while its command can't be run
    (show_launch_command_problems). Drawn here rather than as its layer's border, whose color is a
    CGColor, which PyObjC without its Quartz package passes only as an untyped pointer, with a
    warning each time."""

    shows_a_problem = False

    def drawRect_(self, rect):
        objc.super(LaunchCommandField, self).drawRect_(rect)
        if self.shows_a_problem:
            NSColor.systemRedColor().setStroke()
            outline = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSInsetRect(self.bounds(), 1, 1), 3, 3)
            outline.setLineWidth_(2)
            outline.stroke()


def is_a_plain_press_of(event, keys):
    """Whether a key press is one of keys (characters, as charactersIgnoringModifiers gives them),
    without Command, Option or Control, which other shortcuts use."""
    return (event.charactersIgnoringModifiers() in keys
            and not event.modifierFlags() & (NSEventModifierFlagCommand | NSEventModifierFlagOption | NSEventModifierFlagControl))


def find_the_control_that_has_the_keyboard(window):
    """Returns the control that has a window's keyboard (a text field being typed in rather than
    the field editor that takes its keys), or None."""
    responder = window.firstResponder()
    if isinstance(responder, NSText) and responder.isFieldEditor():
        return responder.delegate()
    return responder if isinstance(responder, NSView) else None


def can_be_reached_with_tab(control):
    """Whether a settings control is in the order Tab and Shift-Tab go through: shown and enabled.
    AppKit leaves switches, pop-ups and buttons out of it unless System Settings > Keyboard >
    Keyboard navigation is on, so the settings window's own controls put themselves in."""
    return bool(control.isEnabled()) and not control.isHiddenOrHasHiddenAncestor()


def build_label_text_with_description(label, description, font):
    """Returns a row's label, then a colon and its description in the lighter color of secondary
    text, such as "Age: time elapsed since the agent was started", on one line that is cut short with "…"
    where its field is too narrow for it."""
    paragraph_style = NSMutableParagraphStyle.alloc().init()
    paragraph_style.setLineBreakMode_(NSLineBreakByTruncatingTail)
    text = NSMutableAttributedString.alloc().init()
    for piece, color in ((label, NSColor.labelColor()), (f": {description}", NSColor.secondaryLabelColor())):
        text.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(piece, {
            NSFontAttributeName: font, NSForegroundColorAttributeName: color, NSParagraphStyleAttributeName: paragraph_style}))
    return text


def make_section_note_field():
    """Returns an empty note in small gray text for under a section's box (SettingsSection's note_field)."""
    note_field = NSTextField.wrappingLabelWithString_("")
    note_field.setFont_(NSFont.systemFontOfSize_(NSFont.smallSystemFontSize()))
    note_field.setTextColor_(NSColor.secondaryLabelColor())
    return note_field


class KeyboardSwitch(NSSwitch):
    """A switch that Tab and Shift-Tab reach, and that Space or Return turns on or off."""

    def canBecomeKeyView(self):
        return can_be_reached_with_tab(self)

    def keyDown_(self, event):
        if is_a_plain_press_of(event, KEYS_THAT_PRESS_A_CONTROL):
            self.setState_(0 if self.state() else 1)
            self.sendAction_to_(self.action(), self.target())
        else:
            objc.super(KeyboardSwitch, self).keyDown_(event)


class KeyboardPopUpButton(NSPopUpButton):
    """A pop-up that Tab and Shift-Tab reach, and whose menu Space, Return or an up or down arrow
    opens; the arrows and Return then choose in it, as in any menu."""

    def canBecomeKeyView(self):
        return can_be_reached_with_tab(self)

    def keyDown_(self, event):
        if is_a_plain_press_of(event, KEYS_THAT_OPEN_A_POP_UP):
            self.performClick_(None)
        else:
            objc.super(KeyboardPopUpButton, self).keyDown_(event)


class KeyboardButton(NSButton):
    """A button that Tab and Shift-Tab reach, and that Space or Return presses."""

    def canBecomeKeyView(self):
        return can_be_reached_with_tab(self)

    def keyDown_(self, event):
        if is_a_plain_press_of(event, KEYS_THAT_PRESS_A_CONTROL):
            self.performClick_(None)
        else:
            objc.super(KeyboardButton, self).keyDown_(event)


class SettingsWindow(NSWindow):
    """The settings window: Esc closes it as its close button does,
    also while a field is being typed in, whose text field would otherwise take Esc as a request
    for completions. Closing saves that field (SettingsWindowController.windowWillClose_). A
    control that Tab or Shift-Tab reaches scrolls into view when the rows are taller than the window."""

    def sendEvent_(self, event):
        if event.type() == NSEventTypeKeyDown and is_a_plain_press_of(event, {ESCAPE_CHARACTER}):
            self.performClose_(None)
            return
        objc.super(SettingsWindow, self).sendEvent_(event)

    def makeFirstResponder_(self, responder):
        made = objc.super(SettingsWindow, self).makeFirstResponder_(responder)
        if made and isinstance(responder, NSView):
            responder.scrollRectToVisible_(responder.bounds())
        return made


class SettingsWindowController(WindowFrameSavingController):
    """Builds the settings window and reports each change to the owner's settings_changed(settings),
    its moves and resizes to window_frame_changed("settings_window_frame", frame), and its closing
    to settings_window_closed(). It asks the owner's find_installed_agent_tools(agent_tools) to
    check the launch commands, which answers with show_launch_command_problems."""

    frame_setting_name = "settings_window_frame"

    def initWithOwner_(self, owner):
        self = objc.super(SettingsWindowController, self).init()
        if self is None:
            return None
        self.owner = owner
        self.settings = None
        self.window = None
        # What the note under the General box says about the download of Kokoro's voices
        # (show_kokoro_download_status), kept for a window built later.
        self.kokoro_download_status = ""
        return self

    @objc.python_method
    def show(self, settings):
        """Opens the window showing these settings, at its last frame while that is on a connected
        screen, else in the middle of the main screen, as tall as its rows; brings an open one
        forward as it is, since every settings change already reaches it (building it again would
        lose its scroll position and an edit under way)."""
        if self.is_open():
            NSApp.activateIgnoringOtherApps_(True)
            self.window.makeKeyAndOrderFront_(None)
            return
        self.settings = dict(settings)
        self.window = self.build_window()
        # The owner checks whether each launch command can be run and answers with show_launch_command_problems.
        self.owner.find_installed_agent_tools(settings["agent_tools"])
        place_window_at_saved_frame_or_center(self.window, settings["settings_window_frame"])
        # The saved height can be from other sections, shown for another "Show as", or from older margins.
        self.fit_window_height_to_rows()
        NSApp.activateIgnoringOtherApps_(True)
        self.window.makeKeyAndOrderFront_(None)
        # The window opens with the keyboard on "Show as", its top control. Left to itself, AppKit
        # passes over a pop-up for the window's initial first responder unless System Settings >
        # Keyboard > Keyboard navigation is on, and gave the keyboard to the first text field.
        self.window.makeFirstResponder_(self.show_as_popup)

    def windowDidResize_(self, notification):
        # A scroll view doesn't widen what it holds, so the rows follow the window's width here
        # (the boxes, the lines between rows and the sidebar's placement note then widen, and the
        # controls move with the boxes' right ends, through their autoresizing).
        self.rows_view.setFrameSize_((self.window.contentView().contentSize().width, self.rows_view.frame().size.height))

    def windowWillClose_(self, notification):
        if notification.object() is self.window:
            # However it closes: a launch command or width being typed is saved as its field stops editing.
            self.window.makeFirstResponder_(None)
            AppHelper.callAfter(self.owner.settings_window_closed)  # once it is no longer visible

    def windowDidChangeOcclusionState_(self, notification):
        """Closes the window once no part of it shows: other windows cover it, or it is on another
        desktop, or the screen is locked. Each setting is saved as it
        changes, and a field being typed in as the window closes (windowWillClose_)."""
        window = notification.object()
        if window is self.window and window.isVisible() and not window.occlusionState() & NSWindowOcclusionStateVisible:
            window.close()

    # ----- building -----

    @objc.python_method
    def build_window(self):
        # A pop-up, as the keyboard shortcut's is.
        self.show_as_popup = self.make_popup(SHOW_AS_TITLES, self.settings["show_as"])
        self.global_shortcut_popup = self.make_popup(GLOBAL_SHORTCUT_TITLES, self.settings["global_shortcut"])
        self.global_shortcut_popup.setToolTip_("Shows AgentCommandTab, and hides it when pressed again.")
        # Shown, in a row of its own under the shortcut, only while macOS refuses the shortcut's key filter.
        self.accessibility_settings_button = KeyboardButton.buttonWithTitle_target_action_(
            "Needs Accessibility: Open System Settings…", self, "openAccessibilitySettingsClicked:")
        self.accessibility_settings_button.cell().setShowsFirstResponder_(True)  # its focus ring, also without Keyboard navigation
        self.accessibility_settings_button.setControlSize_(NSControlSizeSmall)
        self.accessibility_settings_button.setFont_(NSFont.systemFontOfSize_(NSFont.smallSystemFontSize()))
        self.accessibility_settings_button.sizeToFit()
        self.accessibility_settings_button.setToolTip_(
            "The shortcut sees key presses before the app switcher does, which needs Accessibility permissions. "
            "Turn it on for the app that starts AgentCommandTab (iTerm2, when you start it from iTerm2), then click "
            "the menu bar icon")
        self.update_accessibility_settings_button()
        self.appearance_popup = self.make_popup(APPEARANCE_TITLES, self.settings["appearance"])
        self.appearance_popup.setToolTip_("Auto follows the Light or Dark setting in System Settings > Appearance")
        self.voice_notifications_popup = self.make_popup(VOICE_NOTIFICATIONS_TITLES, self.settings["voice_notifications"])
        self.voice_notifications_popup.setToolTip_(
            "Has agent sessions say out loud, in the voice chosen under Voice, "
            "when they ask a question or finish, while their tab isn't the one in front. With Selected sessions, a "
            "click on a row's speaker column, or Enable voice notifications in its menu, chooses the sessions")
        self.voice_of_voice_notifications_popup = self.make_popup(VOICE_OF_VOICE_NOTIFICATIONS_TITLES,
                                                                  self.settings["voice_of_voice_notifications"])
        self.voice_of_voice_notifications_popup.setToolTip_(
            "The voice that voice notifications speak in: one of Kokoro's natural voices (downloaded, 354 MB, once voice "
            "notifications are turned on; until then the macOS voice speaks), or macOS's own voice, the one chosen in "
            "System Settings > Accessibility > Spoken Content. Choosing one plays a sample, a Kokoro voice's once its "
            "files are downloaded")
        # Under the General box while Kokoro's voices are being downloaded, or couldn't be.
        self.general_note = make_section_note_field()
        self.general_note.setStringValue_(self.kokoro_download_status)
        self.start_with_iterm2_switch = self.make_switch(self.settings["app_starts_with_iterm2"])
        self.start_with_iterm2_switch.setToolTip_("Starts AgentCommandTab whenever iTerm2 starts, through a script in "
                                                  "iTerm2's AutoLaunch folder, so it has iTerm2's permissions")
        self.sidebar_mode_popup = self.make_popup(SIDEBAR_MODE_TITLES, self.settings["sidebar_mode"])
        self.edge_popup = self.make_popup(SIDEBAR_EDGE_TITLES, self.settings["sidebar_edge"])
        self.sidebar_width_field = self.make_text_field(str(int(self.settings["sidebar_width"])), 80)
        # Switches, as System Settings has, for the on/off settings.
        self.column_switches = {column_name: self.make_switch(column_name in self.settings["shown_columns"])
                                for column_name in LIST_COLUMN_NAMES_IN_SETTINGS_ORDER}
        self.edge_note = make_section_note_field()
        # Under the Harnesses box while none of the tools' launch commands can be run (show_whether_no_launch_command_can_be_run).
        self.harness_note = make_section_note_field()
        # A General section first: "Show as", the keyboard shortcut with its accessibility button
        # under it, then Appearance, voice notifications, and whether iTerm2 starts the app.
        general_section = SettingsSection("General", [
            SettingsRow("Show as", self.show_as_popup), SettingsRow("Keyboard shortcut", self.global_shortcut_popup),
            SettingsRow(None, self.accessibility_settings_button, continues_the_row_above=True),
            SettingsRow("Appearance", self.appearance_popup),
            SettingsRow("Voice notifications", self.voice_notifications_popup),
            SettingsRow("Voice", self.voice_of_voice_notifications_popup, continues_the_row_above=True),
            SettingsRow(START_WITH_ITERM2_SETTING_TITLE, self.start_with_iterm2_switch)], self.general_note)
        self.list_window_always_on_top_switch = self.make_switch(self.settings["list_window_is_always_on_top"])
        window_section = SettingsSection("Window", [SettingsRow("Always on top", self.list_window_always_on_top_switch)])
        sidebar_section = SettingsSection("Sidebar", [
            SettingsRow("Show", self.sidebar_mode_popup), SettingsRow("Window edge", self.edge_popup),
            SettingsRow("Width", self.sidebar_width_field, "points")], self.edge_note)
        # The columns in a section of their own, above Harnesses.
        columns_section = SettingsSection("Columns", [
            SettingsRow(COLUMN_TITLES[column_name], column_switch, description=COLUMN_DESCRIPTIONS[column_name])
            for column_name, column_switch in self.column_switches.items()])
        # Each agent tool: whether it is used, and below that, indented, its launch command.
        self.include_switches = []
        self.launch_command_fields = []
        harness_rows = []
        for agent_tool in self.settings["agent_tools"]:
            include_switch = self.make_switch(agent_tool["is_included"])
            self.include_switches.append(include_switch)
            # From right after its "Command" label to the box's right end (add_row gives it that
            # width), so the command fields start together; a longer command scrolls inside the field.
            launch_command_field = self.make_text_field(agent_tool["launch_command"], 0, LaunchCommandField)
            self.launch_command_fields.append(launch_command_field)
            harness_rows += [SettingsRow(agent_tool["agent_tool_name"], include_switch),
                             SettingsRow("Command", launch_command_field, continues_the_row_above=True,
                                         control_fills_the_row_after_its_label=True)]
        # The Window section shows only while "Show as" is Window, and the Sidebar section only while
        # it is Sidebar; the sidebar shown for a few seconds from the menu
        # bar icon's menu's "Show sidebar" still uses the Sidebar section's edge and width. Each
        # section: (the "Show as" choice it shows for, or None for every choice, the section).
        self.sections = [(None, general_section), ("window", window_section), ("sidebar", sidebar_section),
                         (None, columns_section), (None, SettingsSection("Harnesses", harness_rows, self.harness_note))]
        self.update_edge_choices()
        self.show_placement_fallback_note(self.settings)

        # Resizable, with the rows in a scroll view, so a window made shorter than its rows scrolls.
        # The rows' view is flipped: rows go from the top down.
        rows_view = FlippedView.alloc().initWithFrame_(NSMakeRect(0, 0, WINDOW_WIDTH, 0))
        self.rows_view = rows_view
        self.lay_out_sections(self.settings["show_as"])
        rows_height = rows_view.frame().size.height
        scroll_view = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, WINDOW_WIDTH, rows_height))
        scroll_view.setHasVerticalScroller_(True)
        scroll_view.setAutohidesScrollers_(True)
        scroll_view.setDrawsBackground_(False)
        scroll_view.setDocumentView_(rows_view)
        window = SettingsWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, WINDOW_WIDTH, rows_height),
            NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskResizable, NSBackingStoreBuffered, False)
        window.setTitle_("AgentCommandTab Settings")
        window.setReleasedWhenClosed_(False)
        window.setContentView_(scroll_view)
        # Tab and Shift-Tab go through the controls from the top one, which has the keyboard when
        # the window opens.
        window.recalculateKeyViewLoop()
        window.setInitialFirstResponder_(self.show_as_popup)
        window.setMinSize_(SMALLEST_WINDOW_SIZES["settings_window_frame"])
        window.setDelegate_(self)
        return window

    @objc.python_method
    def find_what_the_layout_depends_on(self, show_as):
        """The things that change which rows are laid out: the "Show as" choice (which sections show),
        whether the accessibility button shows, and whether the General note, the sidebar's note and the Harnesses
        note say something. The sidebar's note counts only while its section shows: laying the
        rows out again for a note that isn't among them would fit the window's height again, undoing
        a height the user gave it, for nothing."""
        return (show_as, bool(self.accessibility_settings_button.isHidden()), bool(self.general_note.stringValue()),
                show_as == "sidebar" and bool(self.edge_note.stringValue()), not self.harness_note.stringValue())

    @objc.python_method
    def lay_out_sections(self, show_as):
        """Lays out, from the top of rows_view, every section shown for this "Show as" choice, in
        place of what is there, and makes rows_view as tall as they need."""
        for subview in list(self.rows_view.subviews()):
            subview.removeFromSuperview()
        top = TOP_MARGIN
        for shown_for_show_as, section in self.sections:
            if shown_for_show_as in (None, show_as):
                top = self.add_section(self.rows_view, section, top) + GAP_BETWEEN_SECTIONS
        self.rows_view.setFrameSize_((self.rows_view.frame().size.width,
                                      top - GAP_BETWEEN_SECTIONS + ROOM_BELOW_THE_LAST_SECTION))
        self.layout_depended_on = self.find_what_the_layout_depends_on(show_as)

    @objc.python_method
    def lay_out_sections_again_if_needed(self, show_as):
        """Lays the sections out again, and fits the window's height to them, once a section shows
        or hides, or the accessibility button or a note does. A launch command or width being
        typed goes on being typed in its field, unsaved: a note can appear or go at any moment (a
        check of the launch commands answers, a monitor is connected), and the layout, which takes
        every field out and puts it back, would otherwise end the edit and save the half-typed
        text. Only when its field is no longer among the rows (the width, once "Show as" isn't
        Sidebar) is it saved, as when the window closes."""
        if self.find_what_the_layout_depends_on(show_as) == self.layout_depended_on:
            return
        control_that_had_the_keyboard = find_the_control_that_has_the_keyboard(self.window)
        editor = control_that_had_the_keyboard.currentEditor() if isinstance(control_that_had_the_keyboard, NSTextField) else None
        if editor is not None:
            # A copy: PyObjC would hand what string() returns back to AppKit as the editor's own
            # text, which by then is the field's saved one again.
            text_being_typed, selected_range = str(editor.string()), editor.selectedRange()
            control_that_had_the_keyboard.abortEditing()  # ends the edit without saving
        self.lay_out_sections(show_as)
        self.window.recalculateKeyViewLoop()  # Tab goes through the fields shown now
        # Taken out of the window with the views it was among; the keyboard goes back to the control
        # that had it, so Tab goes on from there after "Show as" was chosen with it.
        self.window.setInitialFirstResponder_(self.show_as_popup)
        if control_that_had_the_keyboard is not None and control_that_had_the_keyboard.window() is self.window:
            self.window.makeFirstResponder_(control_that_had_the_keyboard)
            if editor is not None:
                editor_afterwards = control_that_had_the_keyboard.currentEditor()
                editor_afterwards.setString_(text_being_typed)
                editor_afterwards.setSelectedRange_(selected_range)
                editor_afterwards.scrollRangeToVisible_(selected_range)  # in a command longer than its field
        elif editor is not None:
            control_that_had_the_keyboard.setStringValue_(text_being_typed)
            self.controlChanged_(control_that_had_the_keyboard)
        self.fit_window_height_to_rows()

    @objc.python_method
    def fit_window_height_to_rows(self):
        """Makes the window as tall as its rows, keeping its top edge and its width, but no taller
        than the room below its top on its screen, where the rows then scroll (over keeping the window's
        height)."""
        frame = self.window.frame()
        top = frame.origin.y + frame.size.height
        height = self.window.frameRectForContentRect_(
            NSMakeRect(0, 0, frame.size.width, self.rows_view.frame().size.height)).size.height
        screen = self.window.screen() or NSScreen.mainScreen()
        if screen is not None:
            height = min(height, top - screen.visibleFrame().origin.y)
        self.window.setFrame_display_(NSMakeRect(frame.origin.x, top - height, frame.size.width, height), True)

    @objc.python_method
    def add_section(self, rows_view, section, top):
        """Adds a section at top (rows_view is flipped): its bold title, its rows in a rounded box
        under it, and its note under the box while the note says something. A row whose control is
        hidden (the accessibility button) takes no room. Returns the bottom of what it added."""
        box_width = rows_view.frame().size.width - 2 * SIDE_MARGIN  # a wider window's too
        title_field = NSTextField.labelWithString_(section.title)
        title_field.setFont_(NSFont.boldSystemFontOfSize_(NSFont.systemFontSize()))
        title_field.setFrame_(NSMakeRect(SIDE_MARGIN, top, title_field.fittingSize().width, SECTION_TITLE_HEIGHT))
        rows_view.addSubview_(title_field)
        rows = [row for row in section.rows if not row.control.isHidden()]
        box_top = top + SECTION_TITLE_HEIGHT + GAP_BELOW_SECTION_TITLE
        box = NSBox.alloc().initWithFrame_(NSMakeRect(SIDE_MARGIN, box_top, box_width, ROW_HEIGHT * len(rows)))
        box.setBoxType_(NSBoxCustom)
        box.setTitlePosition_(NSNoTitle)
        box.setCornerRadius_(BOX_CORNER_RADIUS)
        box.setBorderWidth_(1)
        box.setBorderColor_(make_section_box_border_color())
        box.setFillColor_(make_section_box_fill_color())
        box.setAutoresizingMask_(NSViewWidthSizable)  # reaches the right margin of a wider window
        rows_view.addSubview_(box)
        for index, row in enumerate(rows):
            row_top = box_top + ROW_HEIGHT * index
            if index > 0 and not row.continues_the_row_above:
                line = NSBox.alloc().initWithFrame_(NSMakeRect(SIDE_MARGIN + ROW_PADDING, row_top, box_width - 2 * ROW_PADDING, 1))
                line.setBoxType_(NSBoxSeparator)
                line.setAutoresizingMask_(NSViewWidthSizable)
                rows_view.addSubview_(line)
            self.add_row(rows_view, row, row_top, SIDE_MARGIN + box_width - ROW_PADDING)
        bottom = box_top + ROW_HEIGHT * len(rows)
        if section.note_field is not None and section.note_field.stringValue():
            section.note_field.setFrame_(NSMakeRect(SIDE_MARGIN + ROW_PADDING, bottom + 4, box_width - 2 * ROW_PADDING, NOTE_HEIGHT))
            section.note_field.setAutoresizingMask_(NSViewWidthSizable)
            rows_view.addSubview_(section.note_field)
            bottom += 4 + NOTE_HEIGHT
        return bottom

    @objc.python_method
    def add_row(self, rows_view, row, top, right):
        """Adds a row's label at the left of its box and its control, then its units, ending at
        right, each centered in the row's height. The control and units stay at the box's right
        end as the window widens; a control that fills the row after its label starts
        SMALLEST_GAP_BETWEEN_A_LABEL_AND_ITS_CONTROL after the label and widens with the window. A
        label with a description reaches up to that gap before its control, so the description
        shows as far as the window's width lets it, and in full in a tooltip while it is cut short."""
        if row.units is not None:
            units_field = NSTextField.labelWithString_(row.units)
            units_size = units_field.fittingSize()
            right -= units_size.width
            units_field.setFrame_(NSMakeRect(right, top + round((ROW_HEIGHT - units_size.height) / 2), units_size.width,
                                             units_size.height))
            units_field.setAutoresizingMask_(NSViewMinXMargin)
            rows_view.addSubview_(units_field)
            right -= GAP_BEFORE_UNITS
        # Placed by what it draws (its alignment rect), so pop-ups, switches and fields end at the same x
        # though their frames have different margins around it. The margins are applied here, since
        # frameForAlignmentRect_ puts a control's top margin at its bottom in a flipped view.
        margins = row.control.alignmentRectInsets()
        label_field = NSTextField.labelWithString_(row.label) if row.label is not None else None
        if row.description is not None:
            label_field.setAttributedStringValue_(build_label_text_with_description(row.label, row.description, label_field.font()))
            label_field.setAllowsExpansionToolTips_(True)
        label_size = label_field.fittingSize() if label_field is not None else None
        label_left = SIDE_MARGIN + ROW_PADDING + (INDENT_OF_A_ROW_THAT_CONTINUES_THE_ONE_ABOVE if row.continues_the_row_above else 0)
        if row.control_fills_the_row_after_its_label:
            drawn_left = label_left + label_size.width + SMALLEST_GAP_BETWEEN_A_LABEL_AND_ITS_CONTROL
            row.control.setFrameSize_((right - drawn_left + margins.left + margins.right, row.control.frame().size.height))
        frame_size = row.control.frame().size
        drawn_width = frame_size.width - margins.left - margins.right
        drawn_top = top + round((ROW_HEIGHT - (frame_size.height - margins.top - margins.bottom)) / 2)
        row.control.setFrameOrigin_((right - drawn_width - margins.left, drawn_top - margins.top))
        row.control.setAutoresizingMask_(NSViewWidthSizable if row.control_fills_the_row_after_its_label else NSViewMinXMargin)
        rows_view.addSubview_(row.control)
        if label_field is not None:
            if isinstance(row.control, NSSwitch):
                label_top = top + round((ROW_HEIGHT - label_size.height) / 2)
            else:  # on the same baseline as the control's text
                label_top = drawn_top + row.control.firstBaselineOffsetFromTop() - label_field.firstBaselineOffsetFromTop()
            label_width = label_size.width
            if row.description is not None:
                label_width = row.control.frame().origin.x - SMALLEST_GAP_BETWEEN_A_LABEL_AND_ITS_CONTROL - label_left
                label_field.setAutoresizingMask_(NSViewWidthSizable)
            label_field.setFrame_(NSMakeRect(label_left, label_top, label_width, label_size.height))
            rows_view.addSubview_(label_field)

    @objc.python_method
    def make_switch(self, is_on):
        switch = KeyboardSwitch.alloc().init()
        switch.setControlSize_(NSControlSizeMini)  # the size System Settings' switches have
        # A switch reports the regular size whatever its control size, and draws a mini one in the
        # middle of that, so its frame is made to fit what it draws: it then lines up at the right.
        switch.setFrame_(switch.frameForAlignmentRect_(NSMakeRect(0, 0, *MINI_SWITCH_SIZE)))
        switch.setState_(1 if is_on else 0)
        switch.setTarget_(self)
        switch.setAction_("controlChanged:")
        return switch

    @objc.python_method
    def make_popup(self, titles_by_value, selected_value):
        """Returns a pop-up of a setting's values, titled from titles_by_value, with selected_value chosen."""
        popup = KeyboardPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, 240, 24), False)
        popup.cell().setShowsFirstResponder_(True)  # its focus ring, also without Keyboard navigation
        add_popup_choices(popup, titles_by_value)
        popup.sizeToFit()  # only as wide as its longest item
        select_popup_choice(popup, selected_value)
        popup.setTarget_(self)
        popup.setAction_("controlChanged:")
        return popup

    @objc.python_method
    def make_text_field(self, text, width, text_field_class=NSTextField):
        text_field = text_field_class.alloc().initWithFrame_(NSMakeRect(0, 0, width, 22))
        text_field.setStringValue_(text)
        text_field.setTarget_(self)
        text_field.setAction_("controlChanged:")
        text_field.cell().setSendsActionOnEndEditing_(True)  # also when the field loses focus, not only on Return
        text_field.cell().setScrollable_(True)  # a text longer than the field scrolls on one line rather than wrapping
        return text_field

    # ----- reading the controls -----

    @objc.python_method
    def update_edge_choices(self):
        """Enables only the outer edges of the menu-bar monitor, where the sidebar goes. When
        neither of its edges is outer (it stands between two monitors), both stay enabled: the
        saved side then picks the outer edge of the monitor nearest it (choose_sidebar_edge)."""
        screens = read_monitors_from_screens()
        outer_edges = ({edge for index, edge in find_outer_screen_edges([screen["frame"] for screen in screens]) if index == 0}
                       or {"right", "left"})
        self.edge_popup.setAutoenablesItems_(False)
        for menu_item in self.edge_popup.itemArray():
            menu_item.setEnabled_(menu_item.representedObject() in outer_edges)
        select_popup_choice(self.edge_popup, self.settings["sidebar_edge"])  # back to the saved edge once it is outer again
        if read_popup_choice(self.edge_popup) not in outer_edges:
            select_popup_choice(self.edge_popup, sorted(outer_edges)[-1])  # "right" if it is outer

    @objc.python_method
    def screen_layout_changed(self):
        """Brings an open window's edge choices and placement note up to date after a monitor was
        connected, disconnected or rearranged; does nothing before the window was first opened."""
        if self.window is None:
            return
        self.update_edge_choices()
        self.show_placement_fallback_note(self.settings)
        self.lay_out_sections_again_if_needed(self.layout_depended_on[0])  # the note can appear or go

    @objc.python_method
    def show_placement_fallback_note(self, settings):
        """Says where the sidebar is when it can't go where the settings ask."""
        self.edge_note.setStringValue_(describe_sidebar_placement_fallback(settings["sidebar_edge"], read_monitors_from_screens()))

    def controlChanged_(self, sender):
        """Changes only the setting that sender controls, on top of the app's current settings, so
        a saved edge that can't be used right now (it borders another monitor) and changes made
        elsewhere (a width dragged at the sidebar's edge) are kept."""
        new_settings = dict(self.owner.settings)
        if sender is self.show_as_popup:
            new_settings["show_as"] = read_popup_choice(sender)
        elif sender is self.global_shortcut_popup:
            new_settings["global_shortcut"] = read_popup_choice(sender)
        elif sender is self.appearance_popup:
            new_settings["appearance"] = read_popup_choice(sender)
        elif sender is self.voice_notifications_popup:
            new_settings["voice_notifications"] = read_popup_choice(sender)
        elif sender is self.voice_of_voice_notifications_popup:
            new_settings["voice_of_voice_notifications"] = read_popup_choice(sender)
        elif sender is self.start_with_iterm2_switch:
            new_settings["app_starts_with_iterm2"] = bool(sender.state())
        elif sender is self.sidebar_mode_popup:
            new_settings["sidebar_mode"] = read_popup_choice(sender)
        elif sender is self.edge_popup:
            new_settings["sidebar_edge"] = read_popup_choice(sender)
        elif sender is self.sidebar_width_field:
            self.read_number_field_into_settings(sender, "sidebar_width", new_settings)
        elif sender is self.list_window_always_on_top_switch:
            new_settings["list_window_is_always_on_top"] = bool(sender.state())
        elif sender in self.column_switches.values():
            new_settings["shown_columns"] = [column_name for column_name in LIST_COLUMNS
                                             if self.column_switches[column_name].state()]
        elif sender in self.launch_command_fields:
            tool_index = self.launch_command_fields.index(sender)
            launch_command_before = new_settings["agent_tools"][tool_index]["launch_command"]
            launch_command = sender.stringValue().strip() or launch_command_before
            sender.setStringValue_(launch_command)
            new_settings["agent_tools"] = replace_agent_tool_field(new_settings["agent_tools"], tool_index, "launch_command",
                                                                   launch_command)
            if launch_command == launch_command_before and sender.shows_a_problem:
                # A command that couldn't be run, entered again as it was, is checked again: its
                # program may have been installed since. (The owner itself starts the check of a
                # changed command as it takes the new settings below.)
                self.owner.find_installed_agent_tools(new_settings["agent_tools"])
        elif sender in self.include_switches:
            new_settings["agent_tools"] = replace_agent_tool_field(
                new_settings["agent_tools"], self.include_switches.index(sender), "is_included", bool(sender.state()))
        self.owner.settings_changed(new_settings)

    def openAccessibilitySettingsClicked_(self, sender):
        NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(ACCESSIBILITY_SETTINGS_URL))

    @objc.python_method
    def update_accessibility_settings_button(self):
        """Shows the button that opens the Accessibility settings only while the owner's global
        shortcut lacks that permission."""
        self.accessibility_settings_button.setHidden_(not self.owner.global_shortcut_lacks_permission())

    @objc.python_method
    def show_launch_command_problems(self, problem_by_launch_command):
        """Gives each launch command's field a red border and an explanation while its command
        can't be run, from the owner's check of the launch commands (find_installed_agent_tools):
        {launch command: "" when it can be run, else why not}. That one check, which the window
        asks for as it opens and the owner starts for an edited command, also decides which tools
        the menus offer, so no command is checked twice (asking the login shell takes a moment).
        Each field shows the answer about its saved command, not about a text being typed in it:
        typed back to the saved command, the field would otherwise have missed that answer for
        good. A field whose command was changed since the check keeps its look until that
        change's own check answers. Does nothing before the window was first opened."""
        if self.window is None:
            return
        for launch_command_field, agent_tool in zip(self.launch_command_fields, self.owner.settings["agent_tools"]):
            problem = problem_by_launch_command.get(agent_tool["launch_command"])
            if problem is not None:
                launch_command_field.shows_a_problem = bool(problem)
                launch_command_field.setNeedsDisplay_(True)
                launch_command_field.setToolTip_(problem or None)
        self.show_whether_no_launch_command_can_be_run()

    @objc.python_method
    def show_kokoro_download_status(self, kokoro_download_status):
        """Says under the General box how the download of Kokoro's voices goes ("" says nothing),
        in an open window and in one opened later."""
        self.kokoro_download_status = kokoro_download_status
        if self.window is None:
            return
        self.general_note.setStringValue_(kokoro_download_status)
        self.lay_out_sections_again_if_needed(self.layout_depended_on[0])  # the note can appear or go

    @objc.python_method
    def show_whether_no_launch_command_can_be_run(self):
        """Says under the Harnesses box, while every tool's launch command shows a problem (so the
        menus that start agent sessions offer no tool), "None of these launch commands can be run:
        Claude Code, Codex, agy". It doesn't say the tools aren't installed: a command with a
        mistyped path can't be run either, and each field's own explanation says which it is. A
        single command that can't be run shows only in its field."""
        no_launch_command_can_be_run = all(launch_command_field.shows_a_problem for launch_command_field in self.launch_command_fields)
        self.harness_note.setStringValue_(
            "None of these launch commands can be run: "
            + ", ".join(agent_tool["agent_tool_name"] for agent_tool in self.settings["agent_tools"])
            if no_launch_command_can_be_run else "")
        self.lay_out_sections_again_if_needed(self.layout_depended_on[0])  # the note can appear or go

    @objc.python_method
    def read_number_field_into_settings(self, text_field, setting_name, new_settings):
        """Stores a whole number typed in text_field, or puts the current value back if it isn't valid."""
        try:
            value = int(text_field.stringValue())
        except ValueError:
            value = None
        if is_valid_setting_value(setting_name, value):
            new_settings[setting_name] = value
        else:
            text_field.setStringValue_(str(int(new_settings[setting_name])))

    @objc.python_method
    def reflect_settings(self, settings):
        """Shows settings changed elsewhere (a width dragged at the sidebar's edge) in an open
        window; does nothing before the window was first opened."""
        if self.window is None:  # show takes the settings when it builds the window
            return
        # A width typed but not saved yet is kept (a click on a switch doesn't end its editing);
        # the field saves it once its editing ends. A field that only has the focus (Tab moved to
        # it) shows the new width.
        width_editor = self.sidebar_width_field.currentEditor()
        width_is_being_typed = width_editor is not None and width_editor.string() != str(int(self.settings["sidebar_width"]))
        self.settings = dict(settings)
        select_popup_choice(self.show_as_popup, settings["show_as"])
        # A row's menu or speaker icon column changes it to "Selected sessions".
        select_popup_choice(self.voice_notifications_popup, settings["voice_notifications"])
        self.update_accessibility_settings_button()  # after a shortcut change, or once the permission was given
        self.list_window_always_on_top_switch.setState_(1 if settings["list_window_is_always_on_top"] else 0)
        if not width_is_being_typed:
            self.sidebar_width_field.setStringValue_(str(int(settings["sidebar_width"])))
        self.show_placement_fallback_note(settings)
        self.lay_out_sections_again_if_needed(settings["show_as"])
