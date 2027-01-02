# How Kūhaku is built

Kūhaku is a set of small Python programs on Debian 13 (or Linux Mint), X11. It is its own session, not an XFCE desktop. The one XFCE part it
borrows is the window manager, xfwm4 (with xfconf, where xfwm4 keeps its settings). Everything else
around the apps is Kūhaku's: keys, keyboard layouts, text size and touchpad (`kuhaku-keys.py`), screen off, sleep, lid,
locking when the screen goes off and battery (`kuhaku-powerd.py`), notifications and which of them show (`kuhaku-notify.py`), all reading
`~/.config/kuhaku/desktop.json`.
Each visible app is a GTK window holding a web page (WebKitGTK): the page draws, Python does the
work. Claude Code does what people ask, in the background, through its command line.

There is no build step and no framework. Every file in the project root is either an app you can
start, a module one of them imports, or a small shell script the session or a key binding runs.

```mermaid
flowchart TB
    subgraph session["Login: kuhaku-session"]
        direction LR
        S[kuhaku-session] -->|keeps alive| K[kuhaku.py<br/>home screen]
        S --> T[kuhaku-tablet.py<br/>touch keyboard]
        S --> L[kuhaku-lock.py<br/>lock screen]
        S --> P[kuhaku-polkit.py<br/>password window]
        S --> KR[kuhaku-keyring.py<br/>keyring password window]
        S --> D[kumo.py daemon<br/>cloud sync]
        S -->|installs| G[kuhaku-guard.py<br/>Claude's safety net]
        S --> W[kuhaku-watchdog<br/>restarts a frozen home screen]
        W -.->|"heartbeat file"| K
    end

    subgraph home["The home screen"]
        K <-->|"messages (JSON)"| HP["index.html + home/*.js"]
        K --- KM["kuhaku_claude · kuhaku_voice · kuhaku_settings · kuhaku_panels<br/>(the Kuhaku class, by subject)"]
        K --- KS["kuhaku_system<br/>battery · Wi-Fi · power · displays · apps"]
    end

    KM -->|"claude -p --output-format stream-json<br/>(one process per tab)"| C[(Claude Code)]
    C -.->|"PreToolUse hook"| G
    keys["keyboard shortcuts<br/>kuhaku-capture, kuhaku-key"] -->|kuhaku.fifo| K

    subgraph apps["Apps (each its own process)"]
        M["miru.py · Miru<br/>files"] --- MP["miru/"]
        Mado["browser.py · Mado<br/>web (Debian's Chromium)"]
        Te["tegami.py · Tegami<br/>mail"] --- TC["tegami_core · tegami_store · tegami_sync · tegami_ai"]
        Ts["tsukuru.py · Tsukuru<br/>making things with Claude"]
        Ka["kansei.py · Kansei<br/>what the computer is doing"]
        Ki["kiroku.py · Kiroku<br/>every AI job, with its cost"]
        Kn["kami.py · Kami<br/>notes and drawings"] --- KN["kami_store · kami_ink · kami_ai"]
        Ei["eiga.py · Eiga<br/>takes into a film"] --- EC["eiga_core · eiga_media"]
    end

    K -->|launches| apps
    M <-->|"status file, cloud.now"| D
    D -->|"rclone bisync"| cloud[(Dropbox · Google Drive)]
    Te -->|"claude -p"| C
    Ts -->|"claude (stream-json)"| C
    KM -->|"jobs.jsonl"| Ki
```

## The pattern every app follows

1. **A GTK window with one WebKit view.** Tegami's and Miru's come from `kuhaku_webapp.py`, which uses GTK 4 and
   WebKitGTK 6 where installed (GTK 3 otherwise) and also runs outside Kūhaku: see `flatpak/README.md`.
   The page lives beside the app (`index.html` + `home/`,
   `miru/`, `kansei/`, `kiroku/`, `kami/`, `mail/`, `ide/`) as plain HTML, CSS and classic scripts. No bundler.
2. **Page to Python**: the page posts JSON to `window.webkit.messageHandlers.<app>`. Python looks the
   message's `type` up in a `MESSAGES` table and calls one method. The home screen's panels (Wi-Fi,
   battery, calendar, Settings…) go one step further: `{"type": "panel", "action": …}` is looked up in
   `kuhaku_panels.PANEL` and runs on a worker thread.
3. **Python to page**: `send(name, payload)` calls a global function on the page
   (`window.showAnswer`, `window.setTabs`, `window.browse`…) with JSON.
4. **Slow work never blocks the window**: it runs on a thread, and its result comes back with
   `GLib.idle_add`.
5. **Best effort, never silent**: what may fail without harm (a missing battery, a file not there yet)
   is caught and written down with `kuhaku_log.report()`, once per place and error, in
   `~/.local/state/kuhaku/logs/<app>.log`. A test fails on any `except Exception: pass`.
6. **No system file dialogs**: when a page asks for a file, Kūhaku's picker opens instead
   (`pick/picker.js` drawing, `kuhaku_pick.py` listing). The home screen shows it in its own page;
   other apps run `kuhaku-pick.py`, which prints the chosen paths as JSON: `WebApp` does this for
   every `<input type=file>` (Tegami), Mado in `Page.chooseFiles`. Outside Kūhaku the desktop's dialog stays.

## The home screen and Claude

`kuhaku.py` is the window: page, keys, menus, the FIFO that keyboard shortcuts write to. The `Kuhaku`
class is assembled from mixins kept by subject:

| Module | What it holds |
|---|---|
| `kuhaku_claude.py` | Questions as jobs. Each tab runs `claude -p … --output-format stream-json` in the background; `jobs.py` decides how many may run (memory, plan limits) and keeps the line; `kuhaku_system.describe()` turns the event stream into the plain words shown while Claude works; the final answer is saved and shown. The home screen may instead use OpenAI's Codex, Google's Gemini CLI, xAI's Grok Build, GitHub's Copilot CLI or a local model (Settings → AI → Home uses, or one tab at a time). |
| `home_ai.py` | The other AIs on the home screen: their command lines, and their events turned into Claude Code's stream-json shape (Grok Build already speaks it; Codex `exec --json`, Gemini CLI `stream-json` and Copilot CLI's `--output-format json` session events are translated), so the rest of Kūhaku reads one shape. |
| `ai_usage.py` | How much of each account's plan is used, asked of the AI's own tool (Claude Code `/usage`, Codex's app server, Antigravity `/usage`; no model is asked), only when someone looks and at most once a minute. Kept by `plan_limits.py`, one file per account; Tsukuru uses it too. The accounts, their sets, marks and which app uses which are `claude_accounts.py`. |
| `kuhaku_voice.py` | Dictation (Whisper, offline, `transcribe.py`) and spoken conversations (Piper, `speak.py`). |
| `kuhaku_settings.py` | Reading and writing every preference on the Settings page. |
| `kuhaku_panels.py` | The panels' actions, one small handler each. The calendar's feeds are kept by `calendars.py`; the Wi‑Fi card's Safety tab reads `kuhaku-netguard.py`'s report. |
| `kuhaku_system.py` | Plain functions that read and change the computer through its own tools (`nmcli`, `bluetoothctl`, `xrandr`, `wmctrl`) and `desktop.json`. No window code. |
| `kuhaku_config.py` | Where things live, the defaults, and the instructions Claude is given. |
| `kuhaku_base.py` | `Home`, the base of every mixin: the state and methods they share, declared once so the type checker and the reader both know them. |

### The apps, file by file

Each app keeps its window in one file and its other parts beside it, by subject:

| App | Files |
|---|---|
| Tegami (mail) | `tegami.py` the window · `tegami_core.py` the `Mail` class, assembled from `tegami_attachments`, `tegami_invitations`, `tegami_accounts` and `tegami_claude` (what they share: `tegami_parts`) · `tegami_store` the local store · `tegami_sync` IMAP and SMTP · `tegami_ai` the assistant, with `tegami_ai_writing` (the owner's voice), `tegami_ai_base` (models, answer shapes, the Claude call) and `tegami_ai_parts` |
| Miru (files) | `miru.py` the window · `miru_files.py` kinds, sizes, USB drives, PDF pages, 3D meshes · `kumo.py` Dropbox and Google Drive |
| Mado (web) | `browser.py` the bar, tabs and modes, run over Chromium · `browser_engine.py` finds and starts Chromium, its profile, the one-time copy of the old sign-ins, the extension · `browser_cdp.py` the DevTools connection · `browser_x.py` Chromium's window under the bar, Mado's keys on it · `browser_web.py` the tracker list, devices, bar scripts · `browser_notes.py` + `browser/notes.js` comments on pages for Claude (Developer mode) · `browser_qt.py` the Qt WebEngine fallback · `browser_webkit.py` the WebKit one |
| Tsukuru (code) | `tsukuru.py` the window · `tsukuru_tools.py` git, GitHub/GitLab/Railway sign-ins, saved state · `tsukuru_chat.py` the chat with Claude · `tsukuru_work.py` checks after each turn, Mado comments, Now, plan limits · `tsukuru_lanes.py` parallel work: sessions on their own git worktree and branch, Land, the queue, the words for helpers (Claude Code's Agent tool, whose progress `tsukuru_chat.Helpers` reads from the stream and the transcripts) |
| Eiga (film) | `eiga.py` the window and its media server · `eiga_core.py` the `Studio`: films (a folder each, `film.json`), takes, Claude's cut and review rounds, the rules it learned · `eiga_media.py` everything that touches pictures or sound, always in its own process with the venv Python (ffmpeg on VA-API, numpy for sync and levels, faster-whisper for the words, the music library's tempo and energy); the window reads the status files it leaves · `eiga_youtube.py` the upload: YouTube Studio in Mado over the DevTools port, as a person would fill it (no API project; nothing public unless chosen) · `eiga_capture.py` filming: a USB camera read once by ffmpeg and split into the recording (VA-API) and a local MJPEG preview, the microphone measured ten times a second for the sound check; the iPhone is a second angle through `kuhaku-eye.py`'s `/film` page (records only between Record and Stop, then sends the clip) · `eiga_score.py` the music builder: an original score synthesised with numpy from a plan Claude fits to the cut · `eiga/` the page. Music keeps a card beside each track (source, licence, credit, Content ID) and each final film gets a "music and rights" record. Taste lives in `~/.config/kuhaku/eiga.json` (cutting and music rules, music changed by hand); after each finished film Claude rewrites both lists. Publishing advice uses a know-how file if one is installed beside Kūhaku (`~/.local/share/kuhaku-local/eiga-publishing.md`) |
| Kami (notes) | `kami.py` starts it, and is the command line Claude on the home screen uses (`kami list`, `read`, `add`, `append`, `todos`) · `kami_window.py` the window · `kami_store.py` the notes on disk: a Markdown file each in `~/Documents/Notes` (or `folder` in `~/.config/kuhaku/kami.json`), no database; a file changed by something else since the page read it is never written over, both versions are kept · `kami_ink.py` drawings, as SVG files that also hold their strokes · `kami_ai.py` the assistant: Claude with no tools, drawings sent as pictures, and it only proposes · `kami/` the page: `words.js` Markdown to lines and back, `ink.js` drawing (a finger in an open drawing, a pen anywhere), `kami.js` the rest. While Kami is in front it writes `kuhaku-notes-front`, and the pen-to-type sheet (`tablet_ink.py`) leaves the pen to it. The home screen's drawing sheet (`home/draw.js`, `kuhaku_draw.py`) uses the same `ink.js` and the same file, and keeps drawings as PNGs in `~/Pictures/ForClaude` |
| Touch keyboard | `kuhaku-tablet.py` · `tablet_keyboard.py` the keyboard window · `tablet_keys.py` layouts and key drawings · `tablet_ink.py` pen writing · `tablet_x11.py` typing into X11 · `tablet_base.py` |
| Gestures | `kuhaku-gestures.py` the swipe between screens · `gestures_overview.py` the cards · `gestures_common.py` windows, icons and swipe distances |

Mado's engine is Debian's own Chromium (the `chromium` package, a dependency), so it is a current Chrome with Google's security fixes as Debian ships them, days after Google. Qt WebEngine lagged by many versions (Chromium 134 in late 2026), and Cloudflare's human check refused it once Mado claimed to be newer than it was.

How it fits together:
- **Two windows that move as one.** Chromium's window is an ordinary one (the window manager looks after it, so its menus, `<select>` lists, pickers and popups work as anywhere), placed so its own tab strip and address bar sit above the top of the screen, exactly under Mado's bar (`outerHeight - innerHeight` measures how much). Mado's bar is a small Qt WebEngine page (`browser.html`, the same as before) in a window of its own, transient for Chromium's, so the two are stacked and raised together; it is marked skip-taskbar, so Kūhaku sees one Mado. Embedding Chromium's window inside Mado's (X reparenting) was tried and dropped: Chromium's dropdown lists never open there.
- **Chromium's top is cut off, not only covered.** The window's X shape leaves out its tab strip and toolbar (`clip_top`; Chromium undoes it on a resize, so it is set again on each change), and a new Chromium window is heard of as it is made (root events) and stays clear until Mado has placed it. A window a page opens (`window.open` with a size) stays its own X window, so the two pages can still talk, but is one of Mado's tabs (`Tab.xid`); only the window of the tab in front is mapped.
- **Chromium's window has class `browser.py`**, as Mado's always had, so the home screen, the switcher and Kansei know it.
- **Mado drives Chromium over the DevTools protocol** on a pipe, never a port (a port answers every program here, sandboxed ones too). `browser_line.py` holds Mado's end and shares it through a socket only this person can open (`$XDG_RUNTIME_DIR/kuhaku-mado-line`): Mado, Eiga and Claude (`browser_line.py tabs`, `browser_line.py call PAGE METHOD JSON`) each get a session of their own, and Chromium outlives a crashed Mado: every tab attached as a flat session, new tabs held until Mado's scripts are in place. Never `Runtime.enable` on a page: human checks detect it. Mado's page scripts (`PAGE_SCRIPT`, which tells Mado when Chromium shows a tab, and the comments) run in their own isolated world; the function they post with (`madoPost`) is given to that world by context id after each navigation (bindings by world name need `Runtime.enable`).
- **Keys.** Mado takes its own keys on Chromium's window before Chromium sees them (X passive grabs: Ctrl+L, Ctrl+T, Ctrl+W, Ctrl+Tab, Ctrl+1…9, F12, Ctrl+Alt+C…); Chromium keeps reload, back and forward, zoom, find, print and save.
- **Private** tabs live in an off-the-record browser context (`Target.createBrowserContext`) with a window of its own; Mado shows one window at a time (the other is withdrawn) and disposes the context with the last private tab. Trackers stopped there are read from the network events of those tabs.
- **Trackers** are stopped by Mado's extension (declarativeNetRequest), written at each start from `browser_web.BLOCKED`, allowed in private tabs too; it also asks YouTube for H.264 (decoded in hardware here).
- **The profile** is `~/.local/share/kuhaku/mado-chromium/chromium`. At its first start it copies the Qt WebEngine Mado's cookies and site storage (`browser_engine.CARRIED`), so nobody signs in again; the originals stay for the fallback. Preferences that keep Chromium's own bars and bubbles away are set again at every start. Cookies stay in the `basic` store, as before: a keyring still locked after an automatic login would otherwise lock every sign-in out.
- **Warm, and never stuck.** Chromium starts with no window (`--no-startup-window`) and lives on with none, so closing Mado (the last tab's window closed from the overview, Ctrl+Q, the bar's Close) only rests it: tabs saved and closed, windows gone, Mado's timers stopped; opening it again brings the tabs back in a new window at once. `kuhaku-session` starts Mado this way (`browser.py --warm`) half a minute after login. A rest after an update ends Mado instead, and a fresh one starts warm. Ctrl+W on the last tab is the one close that clears the tab list. When Chromium crashes (or stops answering) Mado starts again with its tabs; when Mado crashes, the next Mado takes the Chromium still running over (`browser_engine.running`). Chromium's memory saver sleeps tabs left unseen; a sleeping tab comes back as a new target, which Mado puts in the old one's place.
- **Tested for real.** `uitests/test_mado_live.py` runs the real Mado and Chromium on a hidden screen (Xvfb and xfwm4; skipped where missing) and checks the tab row through all of the above; Mado answers `{"ask": "state"}` on its socket for it.
- **Fallbacks.** Without Chromium, or when it does not start, `browser.py` hands over to `browser_qt.py` (Qt WebEngine, pinned to trixie-backports by `os/package/etc/apt/preferences.d/kuhaku-mado`); without Qt WebEngine, `mado` starts `browser_webkit.py`.

Claude runs with the permissions chosen in Settings ("Anything, without asking" by default).
Underneath sits **`kuhaku-guard.py`**, a hook that runs before an AI's tools, installed into every
Claude and Gemini account's settings and Antigravity's at every login (Codex has it from
`/etc/codex/hooks.json`, in the package; Grok and Copilot do not have it yet). It stops only what
cannot be undone: wiping disks, deleting whole folders outright (Claude is sent to the Trash
instead), force-pushing over `main`, sending secrets over the network, adding login keys. Mail about
to go out (a connector's send, reply or forward, or a mail command) it shows with
`kuhaku-approve.py`, which takes only real key presses, not XTest ones; no screen, no answer or a
fault means no. A command that drives Mado (or its scripts) while a mail page is open, without
naming another page, is shown the same way; parts of a command that only read files do not count
(`what_runs`). In that window A asks a tool-less AI about it (`explain`), and the Print keys work. It runs for every session on the computer, not only the
home screen's.

## Never stuck

Kūhaku covers the whole screen, so a frozen home screen leaves nothing to click. Two rules keep that from happening:

- **Slow work never runs in `kuhaku.py`'s process.** Panel actions run on threads, but Python runs one thread at a time: ten seconds of parsing on a thread starves the GTK main loop just as surely, and xfwm4 then offers to force-quit the window. Anything that may take more than a moment in pure Python goes to its own process. The calendar is the example: a big Google Calendar feed (megabytes, ten seconds to parse) is read once per download by `calendars.py index`, run under `nice`, into a small `.json` of the events from a year back to two years ahead; the panel only reads the `.json`. Waiting on a subprocess or the network releases the interpreter, so that is fine on a thread.
- **The way out, if it happens anyway.** `kuhaku.py` touches `~/.local/state/kuhaku/alive` every 2 seconds from its main loop. `kuhaku-watchdog`, started by `kuhaku-session`, stops `kuhaku.py` when that has not changed for about 20 seconds, and the session starts it again at once (open apps are not touched; a wake from sleep never counts). **Ctrl+Alt+Backspace** (`kuhaku-keys.py`, from any app) does the same immediately. Ctrl+Alt+R only reloads the page, which does not help when Python is stuck.
- **The way back, if a new version is broken.** `dev/install` first keeps the version it replaces in `.versions` in the running copy (the newest five). `kuhaku-undo.py` puts the last one back and restarts the home screen; `redo` returns. `kuhaku-session` notes a version that stayed up for a minute (`.versions/ran-well`); when the home screen fails five times in a row and its version was never noted, the session goes back by itself. Settings and personal files are never touched.
- **How updates arrive.** apt brings a new package to `/usr/share/kuhaku/app`; at the next login `kuhaku-start` runs its `kuhaku-update.py`, which puts the files into the person's copy (`~/.local/share/kuhaku`), keeping the version before for `kuhaku-undo.py`. Files the person changed stay while the package's own did not change. A version gone back from is not put in twice (`.from-package`). A copy made by `dev/install` is left alone.
- **A full memory never freezes the computer.** Without room to spare, Linux thrashes long before its own out-of-memory killer acts, and the whole screen stops. The system package gives it room: compressed swap in memory (zram, half the memory) and an 8 GB `/swapfile` behind it, with `vm.swappiness` 100 (`etc/sysctl.d/90-kuhaku-memory.conf`). `kuhaku-tasks.py guard`, started by `kuhaku-session`, then keeps a full memory slow instead of stuck, in steps, every second: when free memory plus free swap falls below 15% it slows the biggest process (lowest processor and disk priority); below 6%, or when processes already wait for memory (`/proc/pressure/memory`), it pauses it (SIGSTOP: it stops growing and moves to swap) with a notice; only below 2%, with nothing left to pause, does it end one. Kūhaku's own pieces, X and xfwm4 are never chosen; a browser tab's own `oom_score_adj` makes it count up to twice its size.
- **Heavy work slows itself, not the computer.** Every Claude job (home screen tabs, Tsukuru's chats and commands, Tegami) runs in its own systemd user scope with a soft memory cap, `MemoryHigh=6G` (`kuhaku_cap.py`), and so does everything it starts, such as a video render. Above the cap the kernel moves that job's own pages to swap and makes it wait; the rest of the computer keeps its speed. The guard above is the line behind it.
- **What is running, and a way to stop it.** **Ctrl+Shift+Esc** opens `kuhaku-tasks.py`: a plain GTK window (no WebKit, so it opens even on a busy computer) of every app with its memory and processor; Stop asks it to close, and after a moment the word becomes Force; Go on lets a paused one continue.

## The network watch

`kuhaku-netguard.py watch`, started by `kuhaku-session`, hears NetworkManager and BlueZ on D-Bus and the neighbour table (`ip monitor neigh`, only the router's address changing counts), then looks once things settle: the Wi‑Fi's lock and the access points around it, the router's hardware address against what it was before (`netguard-known.json`), another address claiming the router's, one secure handshake, the router's plain-text and admin doors (only on networks with a password), DNS, VPN, firewall, open ports, Bluetooth. It never scans other devices. The report is `~/.local/state/kuhaku/netguard.json`; warnings and alerts get one notice a day, its Show opens Wi‑Fi → Safety through the FIFO. With "Ask the AI" on, Claude (`claude -p`, no tools, a JSON schema) reads the findings and the facts, hardware addresses cut to their maker part, and its verdict is kept with the report until the findings change. Both switches are `privacy.netwatch` and `privacy.netwatch_ai` in `desktop.json`; while the watch is off it only listens to that file.

## A phone's hotspot

`kuhaku-hotspot.py watch`, started by `kuhaku-session`, hears the Wi‑Fi card's state from NetworkManager on D-Bus. NetworkManager looks for networks ever more rarely while nothing is found (up to two minutes apart), and a phone shows its hotspot only for a short while. So after a lost connection or a wake, it asks for a scan every 4 seconds, then 10, then 30, and stops after 20 minutes; NetworkManager connects. A hotspot in sight that NetworkManager has given up on is asked for again, three times at most. It does nothing after you disconnect by hand, or when no hotspot is saved. A hotspot is known by its name, or learned the first time (an iPhone's gateway address, NetworkManager's guess for Android) into `~/.local/state/kuhaku/hotspots.json`; only hotspots are asked for by name, so your other networks' names stay off the air.

## The speed of a network

`kuhaku-speed.py watch`, started by `kuhaku-session`, hears NetworkManager on D-Bus. Twelve seconds after a network is joined and the internet answers, it measures the delay, down and up against `speed.cloudflare.com`, keeps the result in `~/.local/state/kuhaku/speed.json` and gives one quiet card. Each direction is held to a few seconds and 40/15 MB; on a metered network or a known phone hotspot to 4/1 MB. The same network is measured again only after six hours. The Wi‑Fi card shows the last result and can measure on request. The switch is `privacy.speedtest` in `desktop.json`, off until chosen.

## Files and state

| Where | What |
|---|---|
| `~/Projects/kuhaku-linux` | This project: the only place Kūhaku is changed. |
| `~/.local/share/kuhaku` | The running copy, written only by `dev/install` (which refuses to overwrite changes made there). Also holds what is never in git: the dictation venv, models, Mado's profile. |
| `~/.config/kuhaku/` | Choices: `config.json`, cloud folders, accounts, `rclone.conf` and `calendars.json` (the calendars' secret addresses; both mode 600). |
| `~/.local/state/kuhaku/` | What changes as it runs: tabs, answers, `claude.log`, `jobs.jsonl` (for Kiroku), cloud sync status, `logs/`, `calendars/` (each feed's `.ics` and its events as `.json`), `alive` (the heartbeat). |
| `system/` | Copies of the system settings Kūhaku changes (`kuhaku-backup` refreshes them, with the home folder written as `$HOME`). |
| `os/` | Kūhaku as its own system: the Debian package and the install image. |

## Checks

`dev/check` runs, in order: compile, `ruff format --check`, `ruff check`, `mypy` (every Python file),
ShellCheck on every shell script, the unit tests in `tests/` (logic, the guard, cloud sync against a real rclone if present, static
rules for the whole project), every page loaded off-screen for script errors, and `uitests/`, which
drive the pages with clicks and keys and compare screenshots. `dev/check quick` (no pages) runs
before every commit; GitHub runs all of it on every push.
