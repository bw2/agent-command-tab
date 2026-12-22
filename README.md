<a href="https://github.com/bw2/agent-command-tab/actions/workflows/test.yml"><img src="https://github.com/bw2/agent-command-tab/actions/workflows/test.yml/badge.svg" align="right" alt="unit tests"></a>

# AgentCommandTab

A macOS app that gives you a list of all AI sessions currently running on your computer (Claude Code, OpenAI Codex, Google Antigravity (`agy`), and others). It shows what each agent is doing, and lets you rename, focus, reorder and move those tabs without interrupting the agents.

## What it does

- **One tree of your agents:** every iTerm2 window and tmux session with at least one agent tab, with its tabs below it, grouped by monitor when you have several. Tabs without an agent are left out, as are the tabs of agent tools turned off in Settings > Harnesses. A window is listed under the title you gave it with iTerm2's Window > Edit Window Title or Rename in the list (both set the same title), else its first agent's folder. To give it that title from the command line, see [Naming a window from the command line](#naming-a-window-from-the-command-line).
- **What each agent is doing:** a status dot and word per tab (asking a question or for permission, thinking, running a tool, running in the background, done, new, idle, paused, error), the context size in tokens and its share of the context window (amber from 50%, red from 75%; not for agy, which doesn't say how large its window is), how long ago the last message of its conversation was written (the Last Msg column, empty while the agent works), and optionally when it started, how long it has run, its memory and CPU use (Settings > Columns chooses the columns and says what each shows, as does the tooltip of a column's title). Yellow dots after a tab's name count the shells and agents it left running in the background. "Done" stays until you look at the tab, and a Claude Code or agy session is "new" until you send it its first message. The menu bar icon counts the agents waiting for your answer, and is light blue while any is, else red while an agent has an error, else green (gray while iTerm2 can't be reached). A tab whose Claude Code session you sent to the background (`/background`, or ← on an empty prompt) goes by that background session, which Claude Code runs outside the tab: its state, name, conversation and processes.
- **Process rows:** a tab whose agent started processes has an arrow that opens a row for each of them (right-click one for Info or Kill). The button at the top right collapses or expands all windows.
- **Control:** double-click to bring a window or tab to the front; press and hold to peek at a tab; rename in place; drag tabs between windows and windows between monitors; start a new agent window from the "+" row at the end of the list, or a new tab from a window row's right-click menu (with the agent tools that are installed and turned on in Settings > Harnesses); duplicate a tab (Claude Code and Codex continue a copy of its conversation, other tools start a new one); type `/compact` or `/clear` (agy: `/compact` only) into an agent waiting at its prompt; end an agent's process; pause agents (with every process they started) before going offline and resume them later, per tab, window or monitor from the right-click menu, or for the selected rows with the button at the bottom right. A pause leaves out the agents it can't stop, which keep running: those in tmux, Claude Code background sessions, whose process Claude Code's own background service runs, and Codex sessions whose turns run in Codex's shared background server, as Codex 0.165 and later run them, since stopping that server would pause every Codex session. Select several rows (Command-click, Shift-click) to act on all their agents at once (a busy agent gets `/compact` or `/clear` when its turn ends), or, when two or more of them are Claude Code or Codex sessions, to ask those to talk to each other: each of them gets your note and how to message the others (a Codex session has no way to message a Claude Code session, and is told so), or, if you choose one of them in the window that shows the note, only that one does.
- **Session info:** right-click a tab row for "Session info", a window with the session's name and its agent's process ID, its age, tab, folder, conversation ID and file, context size, CPU and memory use, and command line, in text you can select and copy. "Copy contact info", below it, copies text to paste into another agent session so that it can message this one: a Claude Code session's name for the SendMessage tool, which only another Claude Code session has, or a Codex session's `codex queue` command, which any agent that can run commands can use.
- **Saved sessions:** save Claude Code, Codex and agy sessions before a reboot, or to come back to them later: right-click a tab row for "Save session", or a window or monitor row, or one of several selected rows, for "Save 3 sessions" (with the number it can save). "Restore sessions…", right below it (grayed out until something is saved) and in the menu bar icon's right-click menu once something is saved, opens the Saved sessions window: the saved sessions under the windows they were saved from, to restore, rename (double-click a name, or select its row and press Return, Command-R or Command-Shift-R) or delete. Its search box (Command-F or "/") works as the list's does: it shows only the saved windows whose name holds the text, with all their sessions, the saved sessions whose name holds it, and, dimmed, those whose conversation does, and a saved window's row then stands for those of its sessions that are listed. A click on a column's title sorts the rows by that column, a second click reverses the order, and a third goes back to the order they were saved in. The two tray icons at the bottom right of the list, left of the pause button, do the same: the tray with the down arrow saves the selected rows' sessions (every session in the list while no row is selected), and the tray with the up arrow opens the Saved sessions window (grayed out until something is saved). A restored session continues its conversation (`--resume` for Claude Code, `resume` for Codex, `--conversation` for agy, after the launch command in Settings) in its own tab when that tab waits at a shell prompt (iTerm2 brings its tabs back after a reboot; a tmux pane counts while its tmux session runs), else in a new tab beside the others of its window, else in a new window. A name you gave a tab or window goes back to it. The tab of the last session comes to the front as soon as its command is typed. A restored session leaves the list once its agent runs in its tab; one that couldn't be restored, or whose agent didn't start within 15 seconds, stays, and an alert says why.
- **Restore after a crash or restart:** without any saving, the app keeps a record of the Claude Code, Codex and agy sessions running in your tabs (updated every 30 seconds). When iTerm2 comes back after your Mac restarted or crashed, or after iTerm2 quit or crashed (or when AgentCommandTab itself starts again), an alert offers to restore the recorded sessions that no longer run, once: "Restore All" resumes them as Restore sessions does, "Choose…" opens a window that lists them to restore some, and "Don't Restore" (or Esc) forgets them. Until the next offer, or until AgentCommandTab quits or restarts, "Sessions from before iTerm2 stopped…" in the menu bar icon's right-click menu opens that window again with the sessions not yet restored. The list is separate from your saved sessions. Sessions you close one at a time leave the record; when every session of a terminal ends at once, as when iTerm2 quits (or when you end your last one), the record keeps them, and before a restart, shutdown or logout macOS tells the app, which then stops updating it.
- **Keyboard:** Return shows the selected tab or window, Delete ends its agent (asking first), R, Command-R or Command-Shift-R renames it, the Right and Left arrows open and close a tab's process rows, Command-E or Command-Shift-E collapses or expands all windows, Command-S or Command-Shift-S opens the Sort pop-up, Command-F or "/" puts the cursor in the search box, typing a name's first letters selects its row, macOS's context menu key (Control-Return since macOS 15) opens the selected row's right-click menu, Command-comma opens Settings, Command-W closes the Settings window, the Saved sessions window, or the list shown as a regular window, and Esc closes the list (with several rows selected, it first keeps only the last one selected), the Settings window or the Saved sessions window.
- **Sort and filter:** sort by status, name, share of the context window, start time, time since the last message, memory or CPU use, or keep the tab order, with the Sort pop-up or a click on a column's title (a second click reverses the order, a third goes back to the tab order, and an arrow after the title shows the direction); hide the idle tabs with one click or Command-I (new ones stay).
- **Search:** the search box at the top of the list shows only the windows whose title holds the text, with all their tabs, the tabs whose title holds it, and, dimmed, those whose conversation holds it: your prompts, the agent's replies and the shell commands it ran, for Claude Code, Codex and agy (not tool output or the files it read). The text matches as one phrase, ignoring case unless "aA" is checked. Return shows the selected tab and empties the search, the Up and Down arrows move between the tabs found, and Esc empties the box, then closes the list. A Codex tab started in the same folder as another Codex tab, with the same `CODEX_HOME`, matches by title only, since its conversation file can't be told apart from the other's; for the same reason its row shows no context size, and it can't be saved or take part in Talk to each other.
- **Your choice of view:** a dropdown under the menu bar icon, a sidebar at the left or right edge of the screen that hides there or stays visible (optionally keeping iTerm2 windows out of its way), at a width you set in Settings or by dragging its inner edge, or a regular window (optionally always on top). Settings > Show as chooses one, and the menu bar icon's right-click menu shows the list as another without changing that setting. Dragging the top bar of the dropdown or the sidebar turns it into the window, and dropping the window on the menu bar icon turns it back into the dropdown.
- **A shortcut from any app:** Shift-Command-Tab (or Command-Fn-Tab, chosen in Settings) shows the list with the first agent waiting for your answer selected (or, while none is, the tab you used before the current one, so Return goes back to it and the shortcut and Return again come back, as Command-Tab does between apps), and hides it when pressed again. The sidebar takes the keys then too, without taking them from the app you were in for good: Return, Esc or a click elsewhere gives them back, and a sidebar set to stay visible stays, the shortcut giving it the keys and, pressed again, giving them back. Selected rows are outlined in macOS's accent color (blue unless changed in System Settings > Appearance), and the current tab's row has a short bar in that color at its left edge and its name in bold; where the list is wide enough, a legend in its bottom bar shows the bar and the outline. While macOS's app switcher is open, the keys still go to it.
- **Voice notifications:** with Settings > Voice notifications set to "All sessions" or "Selected sessions", an agent session says out loud when it asks a question ("The planning session has a question: Which color should the button be?"; for a permission prompt, "is asking for permission to use Bash"; Codex and agy sessions say only "has a question") and when it has finished its turn, whatever it left running in the background ("The planning session has finished"). A turn that Claude Code starts by itself when a background task ends says nothing unless the agent calls a tool in it. It stays quiet while its tab is the one in front, and speaks only once the new state has lasted 3 seconds, so a permission prompt a hook answers at once says nothing. A narrow column of gray speaker icons shows which sessions have them on; click a row's cell in it to turn them on or off. Right after a session speaks, its speaker turns bright yellow, then fades to orange, then red, and back to gray over about a minute, so you can tell which session it was. "Enable voice notifications" (or "Disable") in a tab's right-click menu, or in the menu of several selected rows, turns them on or off for those sessions whatever the setting is, which then becomes "Selected sessions": from "Off", only those sessions have them; from "All sessions", every other session keeps them. With "All sessions", new sessions get them too; otherwise a new session starts without them. The choice belongs to the tab, so it lasts through `/clear` or a new agent started in the tab, and is forgotten when the tab closes. Settings > Voice chooses the voice: one of the 28 English voices of [Kokoro](https://github.com/hexgrad/kokoro), an open text-to-speech model (Heart, American and female, unless you choose another; choosing one plays a sample once Kokoro's files are downloaded), or "macOS system voice", the one chosen in System Settings > Accessibility > Spoken Content. Kokoro needs Python 3.13 or earlier and macOS 13 or later: a copy of the app installed with a later Python, or on macOS 12 or earlier, installs without it and speaks in the macOS voice (after upgrading from macOS 12, reinstall the app, for example with `pipx reinstall agent-command-tab`, to get Kokoro). Kokoro's model files (354 MB) are downloaded from the [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) release into `~/Library/Application Support/agent-command-tab/kokoro` when voice notifications are first turned on with a Kokoro voice, and checked against fingerprints kept in the app; the macOS voice speaks until they are there, and the note under Settings' General box shows the download. Each announcement, or each group of announcements that came together, is spoken by a short-lived process that loads the model (about 520 MB of memory) and exits once done, so the app itself stays small.

## Requirements

- macOS, with iTerm2 3.7 or later and iTerm2's Python API turned on (iTerm2 > Settings > General > Magic > Enable Python API), or tmux 3.2 or later, or both.
- Python 3.10 or later (for an install with pip or pipx).

## tmux

Agents running inside tmux, in any terminal app, are listed next to iTerm2's. Each tmux session is a window row, labeled "tmux:", and each of its tmux windows a tab row, judged by its first pane (as an iTerm2 tab is). The app reads the default tmux server (the one a plain `tmux` command uses) once a second.

Almost everything works as in iTerm2: the states, process rows, /compact and /clear, Talk to Each Other, rename, new tabs and windows (a new window opens in iTerm2 while the app is connected to it, else as a new tmux session), Duplicate, moving a tab within a session or into another session, and Close. Some differences:

- tmux doesn't report agent states, so the app takes Claude Code's own report of each session, and for Codex and agy what their screen shows only during a turn: Codex's turn timer, and agy's "esc to cancel" below its input box (an approval request of either doesn't show as asking). Codex hides its timer while its answer streams in, so a Codex session also counts as working while its conversation file shows a turn that hasn't ended. Agent tools other than Claude Code, Codex and agy aren't recognized in tmux.
- A tmux session has no window of its own, so it is listed with the menu-bar monitor and can't be moved to another monitor, and a tab can't move between iTerm2 and tmux.
- Showing a tab selects it in tmux and switches an attached client to its session, then brings that client's terminal to the front (its iTerm2 tab, or any other terminal app). With no client attached, the app says how to attach one.
- The app can't tell which tab of a terminal app other than iTerm2 is in front, so a "done" tab whose tmux client runs there stays "done" until you show it from the list.
- Agents in tmux can't be paused: tmux restarts a stopped pane's shell at once, which would then take the terminal from the agent.
- Typing into an agent (/compact, /clear, Talk to Each Other) is refused in a tmux window of two or more panes with `synchronize-panes` on, since the keys would reach its other panes too, and while its pane is in copy mode, which would take the keys.

## Install

The `python3` that comes with macOS is too old (3.9), so install with pipx, which [Homebrew](https://brew.sh) installs along with a recent Python:

```bash
brew install pipx
pipx ensurepath                  # puts pipx's programs on your PATH; open a new terminal tab afterwards
pipx install agent-command-tab
```

Then, once:

1. With iTerm2: turn on iTerm2's Python API (iTerm2 > Settings > General > Magic > Enable Python API), then start the app from an iTerm2 tab: `agent-command-tab`. iTerm2 asks whether to let it use the Python API: allow it. From then on, iTerm2 starts the app whenever iTerm2 starts.
   With tmux alone: start the app from any terminal tab: `agent-command-tab`. Nothing starts it for you later, so start it this way again after a restart.
2. Click the "C" in the menu bar. If the list's bottom bar says the hooks aren't installed, click Install Hooks. Claude Code sessions started afterwards report to the app.
3. Optionally, for the Shift-Command-Tab shortcut, give the terminal app you start it from (iTerm2, when iTerm2 starts it) the Accessibility permission (System Settings > Privacy & Security > Accessibility).

If a Homebrew upgrade removes the Python version that pipx made the app's environment with, the app no longer starts, and a copy still running says in its bottom bar that the hooks can't run. Run `pipx reinstall agent-command-tab`, quit the copy still running (Quit AgentCommandTab in the menu bar icon's right-click menu), then start the app again. The hooks name the Python version's folder, so its bottom bar then says they aren't installed: click Install Hooks again.

From a clone of this repository, with Python 3.10 or later as `python3` (`python3 --version` tells):

```bash
python3 -m venv .venv && .venv/bin/pip install -e .
```

The app is then `.venv/bin/agent-command-tab`: start the commands below with that in place of `agent-command-tab`.

## Use

```bash
agent-command-tab                # the menu bar app; restarts itself if iTerm2's connection drops
agent-command-tab dump-snapshot  # prints the current list as JSON
agent-command-tab install-hooks  # adds the app's hooks to Claude Code's settings (remove-hooks takes them out)
agent-command-tab --verbose      # the menu bar app, also printing diagnostics, for bug reports
agent-command-tab --version      # prints the installed version, for bug reports
```

Click the "C" in the menu bar to see the list; right-click it for Settings, to show the list as a popup, sidebar or window, or to quit (Ctrl+C in a tab that started the app ends it too). The first time, iTerm2 asks whether to allow the app to use its Python API.

From its first start on, iTerm2 starts the app whenever iTerm2 starts: the app adds `AgentCommandTab.scpt` to iTerm2's AutoLaunch folder (`~/Library/Application Support/iTerm2/Scripts/AutoLaunch`, or `AutoLaunch` in the folder chosen in iTerm2 > Settings > General > Magic > Custom Python API Scripts Folder, when that is checked), which starts the copy that added it, however you installed it. A script added by another copy is kept while that copy is still installed; once it is uninstalled, the copy you run next adds its own. Started that way, it has iTerm2's permissions, as when you start it from an iTerm2 tab, and writes its output to `~/Library/Logs/agent-command-tab.log`. Turning off Settings > Launch AgentCommandTab whenever iTerm2 is started removes the script. Only one copy runs at a time; starting another prints that one is already running.

The app's hooks, which are Claude Code's, tell a crashed Claude Code agent from one that ended normally (the row of one that crashed, or was killed from outside the app, stays, gray and "exited", for up to 5 minutes while its tab stays open; the row of one that ended normally goes at once), count its background shells and agents, tell when its turn ends while one of those still runs, and tell when a turn ended on an API error (its row then says "error" until the session goes on); only with them is a Claude Code session "new" until its first message. Claude Code runs them in the background, so they don't hold the agent up. The list offers to install them (Install Hooks, at its bottom left) while it lists a Claude Code session and they are missing. The first time the app changes a settings file, it copies it to `<file>.agent-command-tab-backup`. Sessions started afterwards use them. Earlier versions also added hooks to Codex, but Codex 0.165 and later run hooks in their shared background server, which belongs to no tab, so those told the app nothing; the app now takes them out of Codex's `hooks.json` when it starts (and `remove-hooks` does too).

The shortcut needs the Accessibility permission (System Settings > Privacy & Security > Accessibility), because it has to see the keys before macOS's app switcher does. macOS gives it to the app that starts AgentCommandTab, so started from iTerm2, turn it on for iTerm2. Until it is on, Settings show a button that opens that page; after turning it on, click the menu bar icon once, which makes the app try the shortcut again.

### Naming a window from the command line

A window title a command prints (`printf '\033]0;Michelle\007'`) doesn't name a window in the list: a shell prompt can print one too (over ssh, often `user@host:folder` at every prompt), and iTerm2 gives it to every tab of the window, so it can't be told from a name you chose. Have the command also set the iTerm2 variable `agent_command_tab_window_title`. While the app runs, it then makes that title the window's own, as Window > Edit Window Title does, which a title printed later can't change:

```bash
function set_window_title {
    printf "\033]0;%s\007" "$1"
    printf "\033]1337;SetUserVar=agent_command_tab_window_title=\007"  # emptied first, so the same title set again counts
    printf "\033]1337;SetUserVar=agent_command_tab_window_title=%s\007" "$(printf %s "$1" | base64)"
}
```

## Uninstall

pip and pipx remove only the app's own files, so first take out what it added elsewhere. Installed with pipx:

```bash
# stops the app, takes out its hooks and its iTerm2 AutoLaunch script, then uninstalls only if that worked
agent-command-tab clean-up-before-uninstalling && pipx uninstall agent-command-tab
```

Installed from a clone, in the clone's folder:

```bash
.venv/bin/agent-command-tab clean-up-before-uninstalling && .venv/bin/pip uninstall agent-command-tab
```

If the cleanup reports a problem, fix it and run the line again: once uninstalled, the app can't do the cleanup.

Its settings stay in `~/Library/Application Support/agent-command-tab`, and its log in `~/Library/Logs/agent-command-tab.log`. So do the backup copies it made of the settings files it changed (`<file>.agent-command-tab-backup`, beside each file).

## Development

```bash
.venv/bin/python -m unittest discover -s tests -p '*_tests.py'
```

Some tests read files that Claude Code, Codex and agy really wrote, kept in [tests/recorded_agent_files](https://github.com/bw2/agent-command-tab/blob/main/tests/recorded_agent_files/README.md). When a new version of one of them may write its files differently, `python3 dev/record_agent_conversations.py` holds a short conversation with each of them that is installed, in a throwaway folder, and saves the files it wrote to `tests/recorded_agent_files/<tool>/<version>/` (it uses the agents' own sign-in and costs a few cents). A version that has a recording already keeps it, since the tests check what that recording holds, unless the command is told to replace it. The tests then check every recording for personal data and for what the app must find in it whatever the version (its prompt, its context size, the same search texts whether the file is read whole or as it grows); what else a new recording should give goes into `tests/recorded_agent_files_tests.py`.

[dev/RELEASING.md](https://github.com/bw2/agent-command-tab/blob/main/dev/RELEASING.md) describes how to publish a version.

## License

MIT; see [LICENSE](https://github.com/bw2/agent-command-tab/blob/main/LICENSE). The app uses iTerm2's `iterm2` Python package, which is licensed GPL-2.0-or-later. pip and pipx install it alongside as a separate package.
