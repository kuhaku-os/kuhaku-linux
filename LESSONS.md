# Lessons

Kūhaku gets more reliable by never fixing the same kind of fault twice. When a fault is found,
it is fixed at its cause, and then what was learned is written here, with the guard that keeps it
from coming back: a test (`tests/test_lessons.py` or the module's own), a rule in `CLAUDE.md`, or a
check that watches the running computer (`kuhaku-health.py`, `dev/energy`).

How faults are found: `kuhaku-health.py` reads the fault logs and the journal once a day; a fault
that came back on three days of the last week (and is still happening) gets one quiet notice with
a Fix button, which hands the list to Claude in Tsukuru with these instructions. `kuhaku-health.py
now` prints the list at any time.

Each lesson: what happened, the rule, the guard.

## 1. Hear changes, never poll for them (2026-12)

The bar over apps started `xprop` two or three times every 0.8 s, all day; the home screen ran
`wmctrl` every 1.5 s and read the tablet flag every second; the on-screen level read the
brightness every 150 ms; the touch keyboard checked for a password window every 0.4 s; Mado looked for its browser window every 0.2 s forever (23 wake-ups a second, now 5). Each one
is small; together they kept the processor awake.

Rule: anything that waits for a change hears it: X property events (`kuhaku_xwatch.RootWatch`),
Gio file monitors, D-Bus signals, `pactl subscribe`. A slow look (seconds) may remain as a safety
net. A timer under a second is only for an animation, a one-shot, or something bounded in time.

Guard: `tests/test_lessons.py` fails on any new timer under a second that is not listed, with its
reason, in `dev/fast-timers.txt`. `dev/energy` measures wake-ups on the running session.

## 2. The main loop never waits on another program (2026-12)

The home screen asked `wmctrl` for the window list on its main loop; three times it hung for its
3 s timeout, and the whole screen froze with it.

Rule: in `kuhaku.py`'s process (and other windows' main loops), read from X or D-Bus directly, or
run the other program asynchronously. A synchronous `subprocess.run` there is a freeze waiting to
happen.

Guard: the window list is read from X (`RootWatch.windows`), checked against `wmctrl` by
`tests/test_xwatch.py`.

## 3. Only rely on tools that are surely installed (2026-12)

`kuhaku-powerd.py` closed its battery cards by running `gdbus`, which is not installed: the cards
stayed up, and the fault was logged every day.

Rule: speak D-Bus with Gio, X with `kuhaku_x11`; run an outside tool only if the package depends on
it, and then handle `FileNotFoundError` as a real fault.

Guard: `kuhaku-health.py` (a fault that repeats daily is told).

## 4. Expected situations are not faults (2026-12)

Kansei logged every process of ours it may not read (systemd's), the job monitor logged a child
that ended mid-count, the keyring logged a prompt gnome-keyring had already closed, Tsukuru logged
every file outside the project. Noise like this hides the real faults.

Rule: catch the specific, expected exception and carry on quietly, with a comment saying why;
`report()` is for what should not happen.

Guard: `kuhaku-health.py`, which surfaces anything that keeps repeating.

## 5. Offline is normal (2026-12)

The hourly downloads count failed every time it ran just after waking, before the network was back,
and the service showed as failed every day.

Rule: a background job that needs the network skips a round quietly when offline and tries next time.

Guard: `kuhaku-health.py` reads failed services from the journal (failures while the session is
ending are ignored).

## 6. Ask once what does not change (2026-12)

Kumo started the 85 MB `rclone` just to print its version every time it synced; after waking, that
once took over 10 s and failed.

Rule: remember answers that only change with a file (key them by its path, time and size).

Guard: `tests/test_kumo.py` (asked once per binary).

## 7. A timer ends with what it serves (2026-12)

The touch keys in every password and lock window started a timer that was never stopped: each lock
left one more ticking in a process that lives all session.

Rule: a repeating timer belongs to an object; remove it when the object goes (`destroy`), or return
False when it has nothing left to do.

Guard: `tests/test_lessons.py` lists every fast timer; review the reason when adding one.

## 8. Kūhaku does not lean on programs the computer may not have (2026-12)

Miru could not open a zip: it handed archives to "their app", and this computer has no archive
app and no `unzip`, so nothing happened.

Rule: everyday file work (archives, pictures, PDFs) is done with what Kūhaku itself carries
(Python's own `zipfile`, `tarfile`, `gzip`), or the program is a dependency in packaging. Never
assume an outside tool is installed just because most desktops have one.

Guard: `tests/test_miru.py` (`Archives`) unpacks zip, tar.gz and .gz with Python alone, keeps bad
names inside, and leaves nothing behind when it fails.

## 9. Side by side, everything is kept by session (2026-12)

When Tsukuru learned to run several sessions of one project at once, each on its own branch, two
faults showed before they shipped. The checks' and the auditor's results were kept by project, so
the second session's result replaced the first's, and a failure could vanish from view. And the
queue counted only sessions already running: a session still waiting for its worktree was not yet
counted, so two quick starts could fill more room than there was.

Rule: state about work that can run side by side is kept by the thing that runs (the session), not
by where it runs. Room is counted from the moment something is asked to start, not from when it is
seen running.

Guard: `tests/test_tsukuru_lanes.py` (`SideBySide`): the page keeps checks and audits by session,
and the room counts sessions still starting. (The count first took a name the window already used,
`self.pending`, for another thing; `mypy` in `dev/check` caught it: types are a guard too.)

## 10. A link to a folder is not a folder to git (2026-12)

A worktree has none of what git leaves out (installed packages, `.env`), so Tsukuru links them from
the project's folder. `node_modules/` in `.gitignore` matches folders only; the link is a file to
git, and the next "commit everything" would have put it in the repository.

Rule: whatever Tsukuru adds to a worktree is kept out of git by its own exclude line
(`info/exclude`, without the trailing slash), and only what the project already ignores is linked.

Guard: `tests/test_tsukuru_lanes.py` (`test_ignored_packages_are_shared_and_never_committed`).

## 11. A test that makes its own repository clears git's variables (2026-12)

The worktree tests passed under `dev/check`, then failed in the pre-commit hook: git runs its hooks
with `GIT_INDEX_FILE` (and others) set, and every git call the tests made in their own repositories
reached for the project's index instead.

Rule: tests that run git in a repository of their own remove git's `GIT_*` variables first.

Guard: `tests/test_tsukuru_lanes.py` (`Repo.setUp`); the pre-commit hook itself runs them that way.

## 12. Claude Code's defaults move: say what you need, and read every way an end is told (2026-12)

Helpers were asked to start "in the foreground", at most N at once. Claude Code now runs Agent calls
in the background by default: Claude started them all at once, past the cap, and each ended later
with a `<task-notification>` message instead of a tool result. History knew only tool results, so
every background helper showed as failed, and the notification's XML showed as if the person had
typed it.

Rule: a brief names the tool's parameter itself (`run_in_background false`), not a word for it.
Whatever reads a transcript reads every way a helper can end: its tool result and its
notification; Claude Code's own messages are never the person's words.

Guard: `tests/test_tsukuru_lanes.py` (`Splitting.test_a_helper_in_the_background_ends_by_its_notification`
and `test_the_cap_follows_settings_room_and_plan`, which holds the brief to the parameter).

## 13. A layout of two windows checks that both are there (2026-12)

Mado placed Chromium's window so its own toolbar hides under Mado's bar, but once the bar failed
to come up (after a restart, the window placed with the bar's default height and no work area
yet): the page showed with Chromium's toolbar half under Kūhaku's row and no address bar at all,
and nothing ever looked again.

Rule: a layout made of two windows checks now and then that both are there, and puts back the
one that is missing, whatever made it go.

Guard: `browser.py` `find_windows` shows the bar again (and reports it) whenever the shown
window has none; `tests/test_lessons.py` holds that check in place.

## 14. Helpers outlive Claude's last words, and are seen meanwhile (2026-12)

Claude set six helpers to work in the background and said "when they finish, I'll merge
everything". The tab then showed only its pulsing dot. Claude Code in print mode stops background
tasks still running 10 minutes after the last turn, so all six were stopped unseen, and the
promise to go on never came true.

Rule: whoever runs Claude Code for a job lets it wait for its background helpers
(`CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS`, four hours here), and a tab that waits shows what it
waits for: Claude's words so far, each helper, and a guess of the time left.

Guard: `tests/test_lessons.py` (`HelpersOutliveTheTurn`) and `tests/test_system.py` (`Helpers`).

## 15. What comes from outside is not trusted as it says (2026-12)

A review before 0.7.0 found the same kind of fault in four places: an archive's own file modes
and sizes were used as they were (a world-writable file, an unpack that could fill the disk), the
phone page took clips with no limit, Mado would adopt any process that looked like its Chromium,
and plan limits were kept by two copies of the same code, each hiding a failed write.

Rule: sizes, modes and owners from outside are checked before use; a server that receives files
leaves the disk room; a process is adopted only when it is this user's; one thing is kept by one
piece of code.

Guard: `tests/test_miru.py` (`test_no_unpack_fills_the_disk_or_leaves_files_open_to_others`,
`test_a_big_tar_is_counted_only_briefly`) and `plan_limits.py`, shared by the home screen and Tsukuru.

## 16. An animation that never stops is drawn where it is cheapest (2026-12)

The breathing dot shown while Claude works was already slowed from 60 to 12 frames a second in the
page, yet each frame still woke the web engine's processes and X: about 500 wake-ups a second for
a line 1.5 pixels wide, for as long as Claude worked. The recording dot still had a CSS animation
that overrode even that and ran at 60.

Rule: an animation that lasts as long as some work does is not drawn by the web page. The page
lays it out and takes its clicks; GTK draws it over the page (`kuhaku_dots.py`, about 30 wake-ups a
second). A page animation is only for an entrance or a moment.

Guard: `tests/test_lessons.py` (`test_no_endless_page_animation_on_the_home_screen`) fails on an
infinite CSS animation in `home/home.css` that is not on the short list of ones shown only briefly.

## 17. A cut line is not a crash, and how it ended is written down (2026-12)

The health check found "Chromium went (None): Mado starts again" in Mado's log about once a day,
every time just after the computer woke from sleep. `None` meant Chromium was still running: only
Mado's DevTools connection had ended. Mado called that a crash and started over. Mado's reader also
dropped how the connection had ended (a close frame, the end of the stream, an error), so the log
could not say why.

Rule: the end of a connection and the end of the process behind it are two faults, handled apart.
When the line goes and Chromium still runs and answers, Mado takes it over again (as after a crash
of Mado itself) and notes why the line ended. Only a Chromium that has gone or no longer answers,
or a line that goes again within a minute, is healed as a crash and written down as a fault. A
reader that ends always keeps the reason.

Guard: `tests/test_mado_chromium.py` (`LineEnds`): the reason a line ended is kept, and a cut line
with Chromium still running is taken over, not healed.

## 17. A rule added for new data is applied to the data already saved (2026-12)

Kumo learned to drop a folder whose parent is chosen too (`tidy()`), but only when folders were
chosen; a choice saved earlier still held `PiData` and `PiData/20261116`. The two syncs of the same
files each saw the other's work as deletions, and rclone stopped with "too many deletes" for weeks
while the home screen said nothing more than "will retry".

Rule: a rule about what may be saved is applied where the data is read, so older files obey it too.

Guard: `tests/test_kumo.py` (`OldChoices`).

## 18. A wait loop that looks for its own command never ends (2026-12)

A Tsukuru session waited for a type check with `while pgrep -f "tsc -b"; do sleep 10; done`. The
check had finished long before, but `pgrep -f` matched the shell running the loop, whose command
line holds the same words, so the session sat idle until someone stopped it.

Rule: every Tsukuru session is told (`WAIT_NOTE`) to wait for the command it started or read its
output, never to loop on `pgrep -f` or `ps | grep`, and to run builds once in the foreground with a
long enough timeout.

Guard: `tests/test_lessons.py` (`test_tsukuru_sessions_know_how_to_wait`).

## 19. A check that leans on a missing tool says something false (2026-12)

Kansei's Secure Boot check asked `mokutil`, which Kūhaku does not install, so every computer was
told it was "a Mac that starts without UEFI". The failed-login check read a journal the user may not
read and said "None"; the firewall button ran `ufw`, which was not installed either, so it could
never work.

Rule: a security check reads the fact itself (the firmware's own variable, group membership) and,
when it cannot know, says "not visible" instead of a reassuring answer; a fix installs what it needs.

Later the button did install `ufw` and load its rules, but left its service stopped, so Kansei and the
network watch went on saying "off" until a restart. A fix leaves behind the state its own check reads.

Guard: `tests/test_lessons.py` (`test_security_checks_need_no_missing_tools`).

## 20. A reused short name turns one bad frame into a dead mouse (2026-12)

The window overview's `draw()` set `r` to the card corner radius, then reused `r` for the "Close
all" button rect, which is None with fewer than three apps open. Picking an app then crashed on
every animation frame, the pick never finished, and the overview stayed as an invisible window over
the whole screen, so no click reached anything.

Rule: inside a drawing function each short name means one thing; a full-screen overlay must never
depend on its draw finishing to go away.

Guard: `tests/test_lessons.py` (`test_overview_draw_assigns_each_name_once`).

## 21. A screen over everything takes itself away (2026-12)

Clicks stopped reaching anything again after lesson 20 was fixed. That draw fault could only spoil
pictures; the real hole was wider: both swipe screens in `kuhaku-gestures.py` (the sliding row and
the overview cards) are full-screen windows above every app, and each went away only when its
animation finished. Touchégg can lose the end of a swipe, and a fault can stop an animation; either
way the window stayed up, invisible because it shows the screen beneath, and ate every click. The
way out by keyboard, Ctrl+Alt+Backspace, restarted only the home screen and left it there.

Rule: a window that covers the screen has a guard of its own that takes it away when nobody is
using it (no finger for 5 s; cards fully out untouched for 2 minutes), its animation steps catch
every fault and hide it, the guard writes down when it had to act, and Ctrl+Alt+Backspace clears it
(SIGUSR2 to the gestures, or starts them again).

Guard: `tests/test_lessons.py` (`test_swipe_screens_go_away_when_nobody_uses_them`,
`test_a_fault_in_the_overview_animation_hides_it`, `test_ctrl_alt_backspace_frees_the_screen`).

## 22. A clear layer over the page must not have a window of its own (2026-12)

Left clicks did nothing anywhere on the home screen, top bar included; the middle button (given to
the overview) and the overview's own clicks still worked, which looked like a stuck overlay
(lessons 20 and 21). The clicks reached X and Kūhaku's window: the breathing dots' DrawingArea,
laid over the web view since 2026-12-18, had a GdkWindow of its own. `set_overlay_pass_through`
only makes the overlay's window pass events on; a child window inside it still took each click and,
selecting no button events, handed it to nobody.

Rule: a layer drawn over the page is a no-window widget (`set_has_window(False)`), and that clicks
reach the page beneath is tested with a real click, not assumed from a flag.

Guard: `tests/test_dots.py` (`test_the_layer_lets_clicks_through`) clicks through the layer with
XTest and fails without the fix. It clicks on a hidden screen (Xvfb): on the real one it failed now
and then, whenever the mouse moved or another window lay on top.

## 23. Claude Code updates itself only when someone runs it by hand (2026-12)

A newer Opus came out and Kūhaku still offered the old one. Claude Code's own updater runs only in
its interactive terminal; Kūhaku, Tsukuru, Tegami and Eiga all run it headless, so the installed
version stayed put for ten days and its "opus" still meant the older model. Model names in Kūhaku
come from what Claude Code reports, so they were right about the wrong version.

Rule: whatever Kūhaku runs for you, Kūhaku keeps up to date itself. `kuhaku.py` runs
`claude update` once a day (ten minutes after start, then checked hourly), on a thread, never on
the main loop.

Then the menu still said Opus 5.5: it named each choice after the model Claude Code had last
started, and copies kept ready (`kuhaku_warm`) were still the old version. A menu should not guess
from the past: Claude Code answers an "initialize" request with its model list, for free.
`claude_models.py` asks at start and after each update, and the menu names choices from that; an
update also lets the ready copies go.

Guard: `tests/test_lessons.py` (`test_claude_code_is_kept_up_to_date`,
`test_menus_show_the_models_claude_code_offers`).

## 24. A key never replaces what someone is writing (2026-12)

Up at the very start of the home line swapped a long unsent message for an earlier question. The
text was kept only in the page's memory, and the saved draft was overwritten 0.4 s later, so the
message was lost once the line changed again.

Rule: a shortcut may fill an empty line, never one with unsent text in it. Whatever clears written
text (Escape) leaves a way to bring it back.

Guard: `uitests/test_home_ui.py`, `test_up_never_replaces_what_is_being_written` and
`test_up_brings_back_what_escape_cleared`.

## 25. A commit hook does not pass git's own variables on (2026-12)

Committing in a worktree, git tells its hooks which repository this is (`GIT_DIR`). The tests run by
the hook make throwaway repositories, and with that variable set their git commands went to the real
one. Nothing was harmed, but four tests failed and could have done worse.

Rule: a hook drops git's variables (`git rev-parse --local-env-vars`) before it runs anything else.

Guard: `tests/test_guard.py`, `test_the_commit_hook_drops_gits_own_words`.

## 26. A page is looked at on the size of screen it is used on (2026-12)

Kami's notes sat in a narrow centred column. At 1280 wide, where the tests take their pictures, it
looked right; on a real 1920 screen a note began in the middle of nowhere, its drawing a small box.

Rule: one left edge, under the bar's first word. Check a new page at 1280 and at 1900 wide.

Guard: `uitests/test_kami_ui.py`, `test_a_note_starts_top_left_however_wide_the_window`.

## 27. A button that did nothing said nothing (2026-12)

Miru's Open on an AppImage asked for the program that opens such files. There is none, since the file
is the program, and the click ended in silence.

Rule: an action that cannot work is not offered, and one that fails says so where it was pressed.

Guard: `tests/test_miru.py`, `AppImages`; `uitests/test_miru_ui.py`, `Program`.

## 28. A screen with no working mouse is still a screen you can use (2026-12)

When clicks stopped reaching the home screen (lessons 20 to 22), there was no way to reach the top
bar by keyboard: its icons were real buttons, but every one had `outline:none`, so Tab moved focus
nowhere anyone could see, and nothing jumped to the bar.

Rule: keyboard focus is always visible on the home screen (one `:focus-visible` rule over every
control's own style), and F6 moves between the top bar's two halves and the Ask line; Left and Right
move along the bar, Enter presses, Escape goes back.

Guard: `tests/test_lessons.py` (`test_the_home_screen_works_without_a_mouse`).

## 29. A guard covers every way out, not only the shell (2026-12)

The guard watched commands and files, but Claude also has connectors (MCP), and Gmail's could send
mail in the user's name with nothing but its instructions in the way.

Rule: what leaves in the user's name is shown to them first and needs a real key press; no screen,
no answer or a fault means it is not sent. Everything else stays free.

Guard: `tests/test_guard.py`, `AsksBeforeMail`; `uitests/test_approve_live.py`.

## 30. Updates that wait for six in the morning may never come (2026-12)

Debian installs updates around six, on mains power only. A laptop on battery then skips the day, and
fixes for the browser, the kernel and sudo sat waiting.

Rule: daily work on a laptop also has a moment that really happens, here plugging in the charger.

Guard: `tests/test_packaging.py`, `test_updates_catch_up_when_plugged_in`.

## 31. A protection is counted where it runs, not where it was put (2026-12)

The guard was in `~/.claude/settings.json`, and every other account has a settings folder of its own:
a second Claude account, Gemini, Antigravity and Codex worked without it, and nothing said so. Codex
even skips a guard in its own folder silently, until someone trusts it by hand.

Rule: every AI and every account gets the guard, a new one the moment it is added, and each is tried
with its real program. A rule about commands reads commands: text handed to another program
(`<<EOF`) with a line starting "mail" is not mail.

Guard: `tests/test_guard.py`, `OtherAIs` and `test_a_program_that_only_says_mail_is_no_mail`.

## 32. What belongs to a page is not laid over it (2026-12)

Kami's list was a column always there, too big; then a sheet floating over the very words one was
reading, with a square ring left around the mark that opened it.

Rule: a list that belongs to the page opens in the page: same paper, no edge or shadow, the words make
room, and the mark that opened it closes it from the same spot. A click leaves no focus ring behind.

Guard: `uitests/test_kami_ui.py`, `test_the_list_is_part_of_the_page_and_one_mark_opens_and_closes_it`
and `test_a_click_on_the_bar_leaves_no_ring`.

## 33. Every change has a way back (2026-12)

An install replaced the running copy and kept nothing: a version that could not start ended, after
five tries, in a bare terminal, with nothing to return to.

Rule: what is replaced is kept first. A version that has never run well and cannot start gives way
to the one before it by itself; one that has run well is not blamed for a fault from elsewhere.

Guard: `tests/test_undo.py`.

## 34. Someone else's file names change (2026-12)

Antigravity's archive renamed its program from `antigravity` to `antigravity-app`, and the weekly
update failed on the exact name.

Rule: what is read from another maker's download is recognised by what it is, not by one exact name.

Guard: `tests/test_packaging.py`, `test_antigravity_is_found_by_either_name`.

## 35. A deadline never throws words away (2026-12)

Kami gave its page 1.5 seconds to save when closed, then quit whether it had or not. On a very busy
computer the last words typed were lost, and only a test that failed "sometimes" said so. Keys
still on their way to the page were overtaken by the word to close, too.

Rule: a deadline may hide a window, never end work that is still being saved. A test that fails only
on a busy computer is a fault until its cause is known.

Guard: `uitests/test_kami_live.py`, `test_a_page_slow_to_answer_still_saves_when_closed`.

## 36. A link is kept as what it meant (2026-12)

The links under an answer are read from the commands Claude ran. A page opened as `file://$PWD/...`
was kept with the `$PWD` in it, which only that shell understood, so clicking it later failed.

Rule: what is kept from a command is kept filled in; what cannot be filled in is left out, never
offered broken.

Guard: `tests/test_system.py`, `test_the_shells_words_are_filled_in`.

## 37. An update has arrived when it is in use (2026-12)

The package updated `/usr/share/kuhaku`, but each person runs a copy made at their first login, and
nothing ever brought that copy along: other computers installed every release and ran the first one.
On the maintainer's computer `dev/install` hid it.

Rule: a way of delivering is tested from where people receive it: an old home, a new package, a login.

Guard: `tests/test_update.py`.

## 38. What must stay private is said where the files are (2026-12)

The package left out `.gitignore`, so an online backup of a person's own copy would have taken
Mado's profile, cookies and all, into their private repository.

Rule: the list of private things ships with the thing that can be backed up.

Guard: `tests/test_update.py`, `test_a_backup_never_holds_the_browser_profile`.

## 39. The same tools here and on GitHub (2026-12)

GitHub took each day's newest ShellCheck, this computer kept an older one, and every push failed
there for rules nobody saw here, so a red mark stopped meaning anything.

Rule: the checking tools have exact versions (`dev/tools.txt`), raised on purpose, for both.

Guard: `tests/test_packaging.py`, `test_github_checks_with_our_versions`.

## 40. A field has a line, never a ring (2026-12)

The keyboard focus ring was given to fields too. Browsers count a clicked field as focus-visible,
so renaming a tab drew a rounded red box around its name.

Rule: the focus ring is for buttons, links and rows; a field shows its hairline and red caret.

Guard: `tests/test_lessons.py`, `KeyboardOnly`.

## 41. The home screen never zooms (2026-12)

A small pinch on the touchpad zoomed the whole home screen, by a few hundredths: the top bar slid
off the edge and seemed to be missing. Reloading the page kept the zoom; only a restart cleared it.

Rule: a page that is a screen, not a document, takes no pinch.

Guard: `tests/test_lessons.py`, `test_a_pinch_never_zooms_the_home_screen`.

## 42. A dot belongs to its tab (2026-12)

The breathing dots are drawn over the page, so they ignored everything the page does to a tab: a
tab scrolled out of the row left its dot in the empty space beside it, Settings opened with tab
dots on top, and on a zoomed page every dot stood away from its name.

Rule: what is drawn over the page is drawn only where the page itself would show it.

Guard: `uitests/test_home_ui.py`, `DotsStayWithTheirTabs`.

## 43. Reading about a click is not a click (2026-12)

The guard looked for clicking words in every file a command named, so reading Kūhaku's own code with
Gmail open brought up "Let the AI use your mail page?" again and again. A question asked for nothing
teaches people to press Enter. The window also held the keyboard, so the Print keys were dead over it.

Rule: a guard judges what a command runs, not what it reads; in doubt it still asks. A window that
holds the keyboard passes on the keys that belong to the whole computer.

Guard: `tests/test_guard.py`, `test_reading_about_clicks_is_not_clicking`; `uitests/test_approve_live.py`.

## 44. A sideways swipe belongs to the tabs (2026-12)

With an answer open, the answer took every scroll on the page, also a sideways one over the row of
tabs: the tabs stood still and the ones past the edge could not be reached.

Rule: a page-wide wheel handler takes only what nobody under the pointer wants: never a sideways
swipe, never a scroll already used.

Guard: `uitests/test_home_ui.py`, `SwipingTheTabs`.

## 45. What is hidden has no size (2026-12)

The line to write in was measured while it was hidden (Claude working), which gives 0, and that height
stayed: the answer came and there was no line under it, only its buttons.

Rule: never keep a size measured on something hidden; measure when it is shown.

Guard: `uitests/test_home_ui.py`, `test_the_line_is_there_after_an_answer_that_came_while_it_was_away`.

## 46. Half the keys is not the keys (2026-12)

The permission window took only the Print key for a picture; people use Ctrl+Shift+4, and it stayed dead.
The line to ask about the request was hidden behind a key, so it was not found.

Rule: a window that holds the keyboard answers every spelling of a key, by its place on the keyboard where
layouts differ. Where one can write, the line is in sight from the start.

Guard: `uitests/test_approve_live.py`, `test_ctrl_shift_4_takes_a_picture_too`.

## 47. A question asked for nothing is soon not read (2026-12)

The mail question came up for work on Kūhaku's own code: a file that was only edited, compared or removed
counted as a program that clicks, and the word XTest in a comment was enough. The answer to "What is this"
then showed one line under pages of code: it was scrolled to while it still said "Thinking…".

Rule: judge what a command runs, not what it names; replay real commands before and after such a change.
Scroll to an answer when it has come, and give it the room.

Guard: `tests/test_guard.py`, `test_working_on_code_about_clicks_is_not_clicking`;
`uitests/test_approve_live.py`, `test_a_long_answer_is_all_in_sight_under_a_long_request`.

## 48. "Only this computer" is not "only me" (2026-12)

Mado's DevTools listened on 127.0.0.1. That keeps the network out, but every program and every user
on the computer could take over every signed-in page, and so could an app in a sandbox (games from
Steam or Flathub share the computer's network).

Rule: a line that can act for the person is a pipe or a socket in their own runtime folder, never a port.

Guard: `tests/test_mado_line.py`; `uitests/test_mado_live.py`,
`test_chromium_listens_on_no_port_and_others_share_the_line`.

## 49. Installed is not yet on the screen (2026-12)

The missing line to write in (lesson 45) was fixed and installed, and came back an hour later: Kūhaku was
still showing the page it had loaded before. The button for earlier answers was hidden in a new tab, just
when there was nothing else to read while waiting.

Rule: a fix is done when the running copy uses it. When only the page changed, `dev/install` has it loaded
at once; otherwise say plainly that a restart is needed. The line also keeps its height in CSS, whatever is measured.

Guard: `tests/test_lessons.py`, `AnInstalledPageIsShown`; `uitests/test_home_ui.py`,
`test_all_answers_from_a_new_tab_while_claude_works`.

## 50. Two windows that move as one can part (2026-12)

Mado is Chromium's window and Mado's bar. A click on a site's notification while Mado was closed made
Chromium open a window by itself, and a resting Mado took no notice: bare Chromium, no Mado around it.
Mado closed while its tabs were still coming back forgot them, and their window stayed. A bar whose page
had gone had nothing that hid it: it could lie over the home screen, with nothing to close it by.

Rule: a window that comes unasked is taken in or closed, also while resting; what was asked for before a
close is closed when it arrives, and no late timer opens it again. What belongs together is checked against the screen itself, not against
what the program believes, and is shown together or not at all.

Guard: `uitests/test_mado_live.py`, `test_a_notification_clicked_while_mado_is_closed_opens_in_mado`,
`test_closed_while_its_tabs_come_back_leaves_no_window`, `test_the_bar_is_never_on_screen_without_its_page`.

## 51. A new way to drive Chromium changes what pages are told (2026-12)

Mado's line to Chromium became a pipe instead of a port. With a pipe Chromium sets `navigator.webdriver`
on every page: "a program drives this browser". ChatGPT's human check then asked again and again.

Rule: after a change to how Chromium is started, look at what a page sees of it, not only at whether Mado works.

Guard: `uitests/test_mado_live.py`, `test_pages_are_not_told_a_robot_drives_mado`;
`tests/test_mado_chromium.py`, `test_flags_open_no_port`.

## 52. What must not be seen is cut off, not covered (2027-01)

Mado hid Chromium's tabs and toolbar by laying its own bar over them. Whenever the two windows were a moment
apart (a private window opening, a page slow to load, the window moved), Chromium's own face showed. A window
a page opened itself (a sign-in) was left alone: all Chromium, no Mado. A link opened in a new window was
closed before it had said its address, and the page was lost.

Rule: what must never be seen is not on the screen at all (the window's shape leaves it out), and a new window
shows nothing until it is in its place. A new window is heard of from X as it is made, not looked for every
few seconds. Nothing is thrown away before it has said what it is.

Guard: `uitests/test_mado_live.py`, `test_chromiums_toolbar_is_cut_off_and_its_window_stays_in_place`,
`test_a_window_a_page_opens_is_a_tab_under_mados_bar`, `test_a_link_opened_in_a_new_window_becomes_a_tab`,
`test_a_window_chromium_opens_while_mado_is_open_becomes_a_tab`.
