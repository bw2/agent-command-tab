"""The menu bar item: a colored dot followed by the number of asking agent sessions."""

import objc
from AppKit import (NSApp, NSAttributedString, NSColor, NSEventMaskLeftMouseDown, NSEventMaskLeftMouseUp,
                    NSEventMaskRightMouseUp, NSEventTypeLeftMouseDown, NSEventTypeLeftMouseUp, NSEventTypeRightMouseUp, NSFont,
                    NSFontAttributeName, NSFontWeightBold, NSForegroundColorAttributeName, NSMenu, NSMenuItem,
                    NSMinYEdge, NSMutableAttributedString, NSStatusBar, NSVariableStatusItemLength, NSWorkspace)
from Foundation import NSObject, NSProcessInfo

from agent_command_tab.session_status_computation import pick_most_urgent_state
from agent_command_tab.snapshot_data_classes import iterate_agent_session_entries
from agent_command_tab.user_interface.agent_session_outline_view import RESTORE_SESSIONS_TOOL_TIP
from agent_command_tab.user_interface.control_helpers import add_menu_item_that_sends_action_to_target
from agent_command_tab.user_interface.named_colors import build_color_from_name
from agent_command_tab.user_interface.row_text_rendering import DOT_GLYPH_AND_COLOR_BY_STATE
from agent_command_tab.user_interface.saved_sessions_window import AGENT_SESSIONS_FROM_BEFORE_WINDOW_TITLE

AGENT_SESSIONS_FROM_BEFORE_TOOL_TIP = ("Opens the list of the agent sessions that were running when iTerm2 or your Mac last "
                                       "stopped, to restore some of them")

# The menu bar icon: the same filled dot the rows show for a working or asking agent session.
MENU_BAR_DOT_GLYPH = DOT_GLYPH_AND_COLOR_BY_STATE["working"][0]

# The icon color of the most urgent state: the rows' dot color for that state, otherwise green.
ICON_COLOR_NAME_BY_MOST_URGENT_STATE = {state: DOT_GLYPH_AND_COLOR_BY_STATE[state][1] for state in ("asking", "error")}


def count_asking_agent_sessions(snapshot):
    """Returns how many agent sessions in the snapshot are asking."""
    return sum(1 for _, _, agent_session_entry in iterate_agent_session_entries(snapshot)
               if agent_session_entry.status == "asking")


def choose_icon_color_name(snapshot):
    """Returns the icon's color: light blue while any agent session is asking, else red if any has
    an error, otherwise green."""
    states = [agent_session_entry.status for _, _, agent_session_entry in iterate_agent_session_entries(snapshot)]
    return ICON_COLOR_NAME_BY_MOST_URGENT_STATE.get(pick_most_urgent_state(states), "green")


def choose_what_a_click_on_the_icon_does_to_the_dropdown(dropdown_is_shown, dropdown_closed_at, button_pressed_at):
    """Returns "close", "open" or "nothing" for a click on the menu bar icon, at its mouse-up.

    The dropdown closes by itself as the mouse button goes down outside it, on the icon too,
    before the click's mouse-up arrives. A dropdown that closed during this click stays closed,
    rather than opening again, so every click toggles it.

    Args:
        dropdown_is_shown: Whether the dropdown is open (or still closing).
        dropdown_closed_at: When it last began to close, in seconds since the Mac started (an
            event's timestamp), or 0.
        button_pressed_at: The click's mouse-down timestamp, or 0 when that wasn't seen (the
            click then opens it).
    """
    if dropdown_is_shown:
        return "close"
    if button_pressed_at and dropdown_closed_at >= button_pressed_at:
        return "nothing"
    return "open"


class MenuBarStatusItemController(NSObject):
    """Owns the NSStatusItem. A left click shows the list (the owner decides how: toggle_popover
    for the dropdown); a right click shows a small menu.

    The owner (the app controller) has menu_bar_icon_clicked(), show_the_list_as(show_as_choice),
    has_saved_agent_sessions(), open_saved_sessions_window(), has_agent_sessions_from_before(),
    open_window_of_agent_sessions_from_before(), open_settings(), quit() and
    note_application_in_front_before_dropdown(application).
    """

    def initWithPopover_owner_(self, popover, owner):
        self = objc.super(MenuBarStatusItemController, self).init()
        if self is None:
            return None
        self.popover = popover
        self.owner = owner
        self.asking_count = 0
        self.icon_color_name = "green"
        self.has_connection_problem = False
        # For choose_what_a_click_on_the_icon_does_to_the_dropdown: event timestamps, 0 until seen.
        self.dropdown_closed_at = 0
        self.left_button_pressed_at = 0
        self.status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        button = self.status_item.button()
        button.setTarget_(self)
        button.setAction_("statusItemClicked:")
        # The mouse-down only notes when the click began; the mouse-up acts.
        button.sendActionOn_(NSEventMaskLeftMouseDown | NSEventMaskLeftMouseUp | NSEventMaskRightMouseUp)
        self.redraw()
        return self

    @objc.python_method
    def show_snapshot(self, snapshot):
        """Shows how many agent sessions are asking, in the color of the most urgent agent session."""
        self.asking_count = count_asking_agent_sessions(snapshot)
        self.icon_color_name = choose_icon_color_name(snapshot)
        self.has_connection_problem = False
        self.redraw()

    @objc.python_method
    def show_connection_problem(self):
        """Draws the dot in gray while iTerm2 can't be reached."""
        self.has_connection_problem = True
        self.redraw()

    @objc.python_method
    def redraw(self):
        """Draws the dot (the rows' dot glyph) in the most urgent agent session's color (gray during a
        connection problem), plus the asking count in light blue (the color of "asking" everywhere)."""
        dot_color = (NSColor.secondaryLabelColor() if self.has_connection_problem
                     else build_color_from_name(self.icon_color_name, NSColor.systemGreenColor))
        font = NSFont.menuBarFontOfSize_(0)
        title = NSMutableAttributedString.alloc().init()
        title.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(
            MENU_BAR_DOT_GLYPH, {NSFontAttributeName: NSFont.systemFontOfSize_weight_(font.pointSize(), NSFontWeightBold),
                                 NSForegroundColorAttributeName: dot_color}))
        if self.asking_count and not self.has_connection_problem:
            title.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(
                f" {self.asking_count}", {NSFontAttributeName: font, NSForegroundColorAttributeName: build_color_from_name(
                    DOT_GLYPH_AND_COLOR_BY_STATE["asking"][1])}))
        self.status_item.button().setAttributedTitle_(title)

    def statusItemClicked_(self, sender):
        # The button sends this for its three mouse events (initWithPopover_owner_), and also for a
        # press without the mouse: the accessibility "Press" action, which VoiceOver sends. Such a
        # press has no event of its own: the current event is then None (the app took no event
        # yet) or the last event the app took. Only when that is none of the three mouse events
        # does it show that the press came without the mouse; the press then counts as a left click.
        event = NSApp.currentEvent()
        event_type = event.type() if event is not None else None
        if event_type == NSEventTypeLeftMouseDown:
            self.left_button_pressed_at = event.timestamp()
        elif event_type == NSEventTypeRightMouseUp:
            self.show_right_click_menu()
        else:
            if event_type != NSEventTypeLeftMouseUp:
                # A press without the mouse counts as a left click whose mouse-down wasn't seen: the
                # time of an earlier click's mouse-down would keep it from opening a dropdown that
                # closed since that click.
                self.left_button_pressed_at = 0
            self.owner.menu_bar_icon_clicked()

    @objc.python_method
    def note_dropdown_closing(self):
        """The dropdown began to close (the app controller is its delegate): noted as the time of
        the event that closed it, often the mouse-down of a click on the icon, so it is in the
        same clock as the click; without an event (a timer), as the time since the Mac started,
        which event timestamps count too."""
        event = NSApp.currentEvent()
        self.dropdown_closed_at = event.timestamp() if event is not None else NSProcessInfo.processInfo().systemUptime()

    @objc.python_method
    def find_icon_frame_on_screen(self):
        """Returns the icon's frame in screen coordinates (its status bar window's frame)."""
        return self.status_item.button().window().frame()

    @objc.python_method
    def highlight(self, is_highlighted):
        """Highlights the icon as a drop target while the list window is dragged onto it."""
        if bool(self.status_item.button().isHighlighted()) != is_highlighted:
            self.status_item.button().highlight_(is_highlighted)

    @objc.python_method
    def toggle_popover(self):
        """Opens the dropdown, or closes it when it is open or closed during this click."""
        what_to_do = choose_what_a_click_on_the_icon_does_to_the_dropdown(
            self.popover.isShown(), self.dropdown_closed_at, self.left_button_pressed_at)
        if what_to_do == "close":
            self.popover.performClose_(None)
        elif what_to_do == "open":
            self.show_popover()

    @objc.python_method
    def show_popover(self):
        """Opens the dropdown under the icon, sized for its rows, with the keyboard on the rows: not in
        the search box or on another control, whichever AppKit would choose or had it last. The
        owner gives the rows the keyboard once more when the dropdown has opened (popoverDidShow_)."""
        self.owner.note_application_in_front_before_dropdown(NSWorkspace.sharedWorkspace().frontmostApplication())
        NSApp.activateIgnoringOtherApps_(True)  # so the list can take typing (rename)
        list_panel_controller = self.popover.contentViewController()
        list_panel_controller.list_controller.prepare_to_appear()  # the list skips redraws while closed
        button = self.status_item.button()
        # Sized for the screen the icon is on, where the dropdown opens: not always the first screen.
        list_panel_controller.fit_size_to_rows(button.window().screen())
        self.popover.showRelativeToRect_ofView_preferredEdge_(button.bounds(), button, NSMinYEdge)
        list_panel_controller.give_the_rows_the_keyboard()

    @objc.python_method
    def build_right_click_menu(self):
        """Returns the right-click menu: each way to show the list, whatever "Show as" is, without
        changing it, in sentence case as the other menus are; "Restore sessions…" while any are saved;
        the window of the agent sessions from before iTerm2 or the Mac last stopped while it lists
        any; Settings; Quit."""
        menu = NSMenu.alloc().initWithTitle_("")
        restore_items = ((("Restore sessions…", "restoreSessionsClicked:", RESTORE_SESSIONS_TOOL_TIP),)
                         if self.owner.has_saved_agent_sessions() else ())
        if self.owner.has_agent_sessions_from_before():
            restore_items += ((f"{AGENT_SESSIONS_FROM_BEFORE_WINDOW_TITLE}…", "restoreSessionsFromBeforeClicked:",
                               AGENT_SESSIONS_FROM_BEFORE_TOOL_TIP),)
        for title, action_name, tool_tip in (
                ("Show popup", "showPopupClicked:", "Shows the list as a popup under this icon, leaving Show as in Settings as it is"),
                ("Show sidebar", "showSidebarClicked:", "Shows the list as a sidebar, leaving Show as in Settings as it is"),
                ("Show window", "showWindowClicked:", "Shows the list in a window, leaving Show as in Settings as it is"),
                (None, None, None), *restore_items,
                ("Settings…", "settingsClicked:", "Opens the Settings window"), (None, None, None),
                ("Quit AgentCommandTab", "quitClicked:", "Quits AgentCommandTab; the agents in your tabs are left as they are")):
            if title is None:
                menu.addItem_(NSMenuItem.separatorItem())
                continue
            add_menu_item_that_sends_action_to_target(menu, title, action_name, self, tool_tip)
        return menu

    @objc.python_method
    def show_right_click_menu(self):
        self.status_item.popUpStatusItemMenu_(self.build_right_click_menu())

    def restoreSessionsClicked_(self, sender):
        self.owner.open_saved_sessions_window()

    def restoreSessionsFromBeforeClicked_(self, sender):
        self.owner.open_window_of_agent_sessions_from_before()

    def showPopupClicked_(self, sender):
        self.owner.show_the_list_as("popup")

    def showSidebarClicked_(self, sender):
        self.owner.show_the_list_as("sidebar")

    def showWindowClicked_(self, sender):
        self.owner.show_the_list_as("window")

    def settingsClicked_(self, sender):
        self.owner.open_settings()

    def quitClicked_(self, sender):
        self.owner.quit()
