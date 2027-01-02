# Changelog

What changed in each release of Kūhaku. Versions follow [semantic versioning](https://semver.org); the
number lives in `VERSION`, and each release is a git tag (`v0.3.0`).

## Not released yet

Eiga (映画), the film app, is in this repository but not in the package until it is released.

- **As many AIs as you work with.** Settings → AI → Add a set of accounts makes one for each client or team, with its own Claude, OpenAI, Gemini, Grok and Copilot. Give a set your own name and one of ten marks; the mark shows in the top bar, and a new name signs nobody out.
- **How much is left, before you switch.** Rest the pointer on who answers in the top bar and see how much of that plan is used and when it starts again. The list shows it for every Claude and OpenAI account, and so does Settings → AI. Tsukuru shows it beside each AI it can build with, Gemini too. The numbers come from each AI's own tool when you look, and asking uses nothing. The calendar, which showed them before, is only a calendar again; tokens per job are in Kiroku.
- **Which AI works where.** Notes can now have its own AI, like Mail and the dev tools, and the home screen's choice lists every account in one place.
- **Only Mado, never Chromium.** Chromium's own tabs and toolbar are cut off its window, so they no longer show for a moment when a window opens or a page is slow. A window a page opens, such as a sign-in, is now a tab in Mado, and a link opened in a new window is no longer lost.
- **Close others.** Ctrl+Shift+W in Mado closes every tab but the one you are on. It closed that one too.
- **Mado no longer calls itself a robot.** Since its control line became private, Chromium told every site that a program was driving it, and human checks (ChatGPT's) could keep you out. It now says what is true: a person is.
- **Mado never leaves half of itself behind.** A site's notification clicked while Mado is closed opens in Mado, not in a bare Chromium window. Closing Mado while its tabs are still coming back closes all of it, and its bar is never on the screen without its page.
- **Earlier answers while you wait.** While Claude works, the button beside the + opens this tab's conversation, or all your answers in a new tab. Read any of them; the work goes on.
- **Mado's control line is private.** Chromium's remote control was an open port on this computer, which any program, any other user and any sandboxed app could use to act in your signed-in pages. It is now a private line only you can open.
- **Your apps in your order.** Swipe up with three fingers, hold a card and move it where you want it (or Shift+Left and Shift+Right). The sideways swipe follows the same order; the home screen always stays first.
- **The mail question comes up less.** Kūhaku no longer asks about your mail page when an AI only edits or tests code. When you ask about the request, the answer has the window to itself.
- **How fast is this network?** The Wi‑Fi card measures the speed when you ask. Switch it on in Settings → Privacy and each network is measured when you join it, with one quiet card; on a phone's hotspot it uses only about 5 MB.
- **Your phone's hotspot, found sooner.** After sleep or a lost connection, Kūhaku looks for the hotspots you have used every few seconds, by name, instead of up to two minutes apart. It stops after a while, and stays quiet when you disconnect yourself.
- **Which account is signed in.** Settings → AI shows the email address (or GitHub name) under each AI you are signed in to.
- **Early versions.** Settings → Updates → Early versions brings new versions before everyone else gets them, for people who like to help. Every version is now rehearsed on a bare Debian first: installed, logged in to, updated from the released one, and given a broken update to recover from.
- **Tell us what does not work.** Settings → About → Report opens a report in Mado, filled in with your versions, computer model and where in Kūhaku the faults of the last week were, never what they said. You read it and send it yourself (it needs a GitHub account).
- **Updates reach you.** Until now a newer package did not change the copy of Kūhaku a person already had. Now it does, at the next login; what you or Claude changed is kept.
- **An online backup never takes the browser along.** On computers installed from the package, a backup of Kūhaku to GitHub would have included Mado's profile with its cookies, in the person's own private repository.
- **A way back.** The last five versions installed from the project are kept, and `kuhaku-undo.py` returns to the one before (`redo` undoes that). If a new version cannot start, Kūhaku goes back by itself and says so.
- **Kami keeps your last words on a busy computer.** Closing a note right after typing could lose them when the computer was very slow.
- **Antigravity updates again.** Its download had renamed the program inside.
- **The guard covers every AI and account.** Each Claude and Gemini account, Antigravity and Codex now ask the same guard before they act; until now only the first Claude account did. A command that would click or type in a mail page open in Mado is shown first too.
- **Ask before you allow.** When Kūhaku shows what an AI wants to do, just type in the line to ask about it: an AI with no tools explains it in plain words, and only you can allow it. The question also says what you had asked for, and the picture keys (Print, Ctrl+Shift+4) work over it.
- **Fewer needless questions.** A command that only reads code about clicking no longer counts as using your mail page.
- **Mail waits for your key.** When an AI wants to send, answer or forward mail through a connector or a mail command, the message comes up on the screen: Enter sends it, Escape does not. Keys pressed by a program do not count. Drafts and everything else stay free.
- **Updates when you plug in.** Security updates also install when the charger is connected, not only around six in the morning. AppArmor, which confines the programs it has rules for, now comes with Kūhaku.
- **Kami (紙), notes.** Write, make lists and to-dos, add pictures, and draw with a finger, a pen or the mouse right in the note. Every note is a plain Markdown file in Documents/Notes. Ask it to tidy a note, sum it up, take out the to-dos, read your handwriting or answer from all your notes; it only proposes, you put it in. Take things out as text, Markdown, PDF or a picture. It sits on the bar beside Tegami. All open to-dos are on one page, and the home screen can read your notes and add to them.
- **The model, one click away.** Talk, add a file, draw and earlier messages now sit in one row under the line on the home screen, with the model's name at its end. Click the name, or the red line itself, to choose another model for the open tab.
- **Draw to explain.** A pen under the line on the home screen (or Ctrl+D) opens a sheet to draw on with a finger, a pen or the mouse. Add puts the drawing in your question as a picture; open it again before sending and it goes on.
- **Up never replaces what you are writing.** On the home screen, Up brings back earlier questions only when the line is empty; text cleared with Escape comes back with Up.
- **A network watch.** Wi‑Fi → Safety says how safe the network you are on is: the Wi‑Fi's lock, a copy of its name with no password nearby, an access point that doesn't belong, a router that changed or is being impersonated, secure websites that fail their check, plain-text router logins, the VPN, the firewall, Bluetooth left visible or a device paired since. It looks again whenever the network or Bluetooth changes (it hears it, it doesn't poll) and gives one quiet card when something is worth a look. With the AI on, Claude reads what was found and says in a sentence what it means. Both are switches in Settings → Privacy.
- **Eiga (映画), films from your takes.** Bring in the camera files and the separate mic's recordings: Eiga makes light review copies on the graphics chip, lays each recording under the take it belongs to, measures the sound, hears every word offline and says which takes are ready and why. Claude cuts a first draft from a short brief; you watch it, press N to leave a note at the moment, and send the notes for the next draft, with Claude's reply under each. The final renders in 4K or 1080p at streaming loudness, with captions. Rules from your notes carry over to every film.
- **Eiga chooses the music and learns your taste.** A music library (~/Music/Eiga, a card beside each track for its credit and mood) is listened to for tempo and energy; Claude picks a track per part of the film, or silence, under the voice with a held duck. Change the music under any shot in Review and a new draft renders at once; your changes and notes become cutting and music rules, tidied after every finished film, and shown on the Learned page.
- **Film in Eiga.** Any USB camera (a webcam, a capture card, a camera in USB streaming mode) shows live and records on the graphics chip; an iPhone joins as a second angle by opening a page in Safari, recording only between Record and Stop. A live sound check says when the room is too loud or the mic too far, while it can still be fixed. R records, M marks a moment for Claude, F fills the screen; each take goes straight into the film.
- **Music with its rights, and music of your own.** Every track keeps where it comes from (a link you can click), its licence, credit and whether Content ID may claim it; each finished film gets a record of which music plays where. "Compose it" makes an original score fitted to the cut, on this computer, with nothing to license.
- **Publish to YouTube from Eiga.** Claude suggests titles, a description with chapters and music credits, tags, when to post and what to watch out for; pick a still for the thumbnail and who can watch, and Eiga fills in YouTube Studio in Mado for you. Nothing is public unless you choose Public.

## 0.7.1 — 2026-12-19

### Changed
- **Mado blocks ads with uBlock Origin Lite.** A pinned, checked release loads beside Mado's own extension; far fewer ad and tracking frames get through.
- **Lighter while Claude works.** The breathing dots on the home screen are drawn by Kūhaku itself instead of the web page, about twenty times fewer wake-ups while Claude works. The recording dot breathes with the others.

## 0.7.0 — 2026-12-18

### New
- **Other AI apps, your choice of what sits on the bar.** The installer offers ChatGPT (OpenAI), Grok Build (xAI) and Antigravity (Google) beside the Claude app, fetched from their makers once online, and asks which of them sit on the bar; Settings → AI → On the bar changes it later, so any of them can join Claude or take its place. Each has its own mark in Kūhaku's pen. Antigravity, which Google ships only as an archive, is kept current weekly; the others update through apt.
- **Choose your AI when installing.** The installer asks which AI the home screen uses (Claude, ChatGPT through Codex, Gemini, Grok or Copilot) and how freely it may work; at the first start, once online, Kūhaku fetches it and opens its sign-in. Choosing ChatGPT or Grok also offers its app, in Claude's place on the bar.
- **Tsukuru works in parallel.** Sessions can each work on their own branch and be landed when ready; more work waits in a queue, and a session can split its task among helpers (forks of itself, or a fresh Haiku), a few at once, with what each split saved. History is a page by day, with what each session did, a short name Claude gave it, and what it would have cost at API prices; each project remembers its AI and model.
- **Helpers at work, in sight.** While Claude's helpers work, the home screen shows what Claude has said so far, how many helpers are done, each one's latest step and a guess of the time left, so a quiet tab is never a mystery.
- **One switcher for who answers.** Every AI and every account in one place, and a Claude sign-in that is never lost: an ended sign-in leads straight back in, in a private Mado tab.
- **Miru unpacks archives.** A look inside zip and tar files with Space, and Unpack here; nothing is written outside the folder, and an unpack never fills the disk. Text previews can be searched (Ctrl+F).
- **Kūhaku learns from its faults.** A daily health check finds faults that keep coming back and offers a Fix; every fix is kept as a lesson with a test so it cannot return.
- **Right click to close.** On the bar, in the overview and in the open apps list, a right click on an app offers Show, Close or Close all; on the bar over apps, close the app in front or go home and keep it.
- **Mado's downloads** on its bar, a + that is always there, Close all on the tab row, and modes that say what they are.
- **Wi‑Fi password** with Show and Hide beside the field.
- Pictures and files named in a question on the home screen open with a click.
- The Claude desktop app and your Flathub apps update themselves with the system.

### Changed
- **Mado stays warm and heals itself.** Closing Mado rests it and it opens again at once; a Chromium crash brings it back with its tabs. Memory saver is on, a tab that slept keeps its place, and on battery it saves energy. An address being typed is looked up before Enter (never in a private window).
- **Lighter and quieter.** The home screen, the bar and the on-screen level hear changes from X instead of polling, so an idle computer wakes far less.
- **Plan limits per account.** Each Claude account keeps its own limits: one used-up plan never holds back another, and a limit whose reset time has passed no longer holds anything back.

### Fixed
- Mado: Chromium's blank start page and its toolbar never show; a page shown without the bar gets the bar back; Mado only ever takes over its own user's Chromium.
- Tabs: the open tab always shows its ×, and the line keeps where it was scrolled.
- Tsukuru commits by itself after a restart, and when its auditor only advises.
- Kumo asks rclone its version once, not at every sync.

## 0.6.0 — 2026-12-06

### New
- **What is running, and a computer that never freezes on a full memory.** Ctrl+Shift+Esc shows what is running. Compressed swap and a swap file give memory room, and a guard slows, then pauses, the biggest program before a full memory could freeze the screen; Claude's own jobs run under a soft memory cap.
- **Fable** can be chosen as a model in Settings and in each tab.

### Changed
- **Mado runs on Chromium itself.** Mado is now real Chromium (Debian's, kept current by its security updates), not the Qt WebEngine copy that lagged many versions behind. It looks and works as before: the one quiet bar, tabs as dots, Private and Developer modes, favourites, comments for Claude. Sites that refused the old engine (Cloudflare's human check on Alza, Heureka's shops, checkouts) open at once, Chromium's own developer tools sit under the page, and nobody has to sign in again: the first start brings the old sign-ins over. Without Chromium, Mado starts as before on Qt WebEngine.

### Fixed
- **Cloudflare let Mado through again.** The Qt WebEngine Mado said it was today's Chrome on an older engine, which Cloudflare's check never passes; it now gives its real version (only Slack, which refuses older Chrome, is told today's).
- **Links from the Claude app open in Mado.** The app starts links without ~/.local/bin on its path, so Kūhaku's app entries now name their programs by full path.
- **Uploads in Mado use Kūhaku's picker** on Chromium too, and Chromium's own "Open link in incognito window" opens a Mado private tab.
- **Closed tabs stay closed.** Closing the last tab no longer brings the old ones back next time; if a save ever drops many tabs at once, the list before it is kept.
- **Routers and cameras you trusted stay trusted** on Chromium: devices trusted in the old Mado open without a warning, and going past Chromium's warning for a new one is remembered from the next start.
- **Mado counts once** in the list of open apps, and plain Chromium stays out of the app list.
- **Miru** plays video and sound again, and copies with a true progress bar that waits for the drive.

## 0.5.0 — 2026-12-04

### New
- **Settings, redrawn.** Settings now look like the rest of Kūhaku's design: the places on the left in three groups (You, Computer, System) under **Find a setting**, which finds any setting by name and opens nothing else (Enter asks Claude when nothing matches); one place at a time on the right, with a title, one line on how things stand, and each setting as a name, a grey hint and its control on one right edge. Switches are a square, levels a bar beneath their name, long choices a list. New places: **Battery** (the charge with the tick where it will stop, Protect the battery, Fill for a trip, the last hours and the battery's health, all in Settings now), **Network** (Wi‑Fi on or off, then networks, VPN and Bluetooth), **Storage** and **About**. Nothing was taken away.
- **Notices, Privacy, and Language and time in Settings.** Notices: quiet for an hour, until 7:00 or always (urgent ones still show, everything waits in the list), cards without their words, how long a card stays, and any app quieted on its own. Privacy: lock when the screen goes off, lock now, the fingerprints, what the AI may do and its safety net, whether it may look through your phone, and forgetting the kept answers or the phone's last picture. Language and time: keyboard layouts (Alt+Shift moves between them) beside the clock and time zone.
- **One click back to what Claude showed you.** When Claude opens a page, a file, a folder or an app while it works (in Mado, Miru or any other app), or makes a new file in your home folder, its answer ends with quiet links to them, so you can open them again later in the same app without asking.
- **Earlier messages as a chat.** Answers still fade away on their own, but a history button beside the line (and above an answer) shows the tab's whole conversation as one quiet chat, oldest first, newest at the bottom, also while Claude is still working (beside the + for the next message). Esc goes back and never stops the work.
- **Comments on web pages, for Claude.** Mado's Developer mode has **Comment** (Ctrl+Alt+C), opened and closed by its icon like the tools: open, point at anything on a page, a site of yours or any other, click, and write what should change. A red pin stays on the spot. The open comments are listed under the bar, which counts a site's open comments and hands them all to Claude on the home screen in one click; Claude finds the project, makes the changes and marks each done, and the pins go. Ask later instead ("do my Mado comments") and it works the same way. The page's own scripts never see the comments.
- **Developer tools fold away.** Their close button now works (Developer mode stays), the bar shows and hides them, and puts them under the page or beside it.
- **Kūhaku updates itself.** Its own signed package source (`https://www.kuhaku.space/apt/`): new versions of Kūhaku now arrive with the system's other updates, checked against Kūhaku's key, instead of being downloaded by hand.
- **Any AI on the home screen.** The home screen can ask OpenAI (Codex), Gemini, Grok or a model on this computer instead of Claude: Settings → AI → Home uses, or First steps, or one tab at a time. Their steps show the same way Claude's do.
- **Adding pictures for Claude, the Kūhaku way.** The picture button opens a calm picker over the home screen instead of the system's file dialog: recent screenshots (or Pictures, Downloads, Desktop) as a grid, newest first. Space looks closer, arrows move, click or X chooses several, Enter adds. Other walks your home folder in the same picker; the system's file dialog is gone.
- **Any file for Claude, not only pictures.** The home screen's add button now offers every kind of file: recent files from Downloads, Documents, Desktop and Pictures, or any folder through Other, with Space showing a PDF's first page or a text's first lines. Pictures are still copied into Pictures/ForClaude; other files are named in the line where they are.
- **No more system file dialogs.** Attaching files in Tegami and uploading on web pages in Mado now open Kūhaku's own picker, the same calm grid as Add a picture: recent files, Downloads, Documents, Desktop, Pictures and Other to walk your home folder. Space looks closer: pictures large, a PDF's first page, a text file's first lines. Outside Kūhaku, Tegami keeps the desktop's own dialog.
- **Grok.** xAI's Grok Build joins Claude, OpenAI and Gemini in Settings → AI, for the home screen, Mail and Tsukuru.
- **Copilot.** GitHub's Copilot CLI joins them too: one subscription, several models, often already there through work or school.
- **First steps.** People who add Kūhaku to Debian or Mint without its installer get one quiet page at the first start: sign in to Claude, and to OpenAI (Codex) or Gemini if they like, how freely Claude works, and video formats. OpenAI's and Google's tools are fetched from npm the first time they are chosen (also from Settings → AI, where signing in to them used to fail when they were missing). Other programs: just ask. It shows once, and stays in Settings → Updates → First steps.

- **Battery care.** Plugged in, the battery stops at 80% (the firmware holds the limit, on ThinkPads and most other laptops). It fills to 100% when you will need it: before a trip in your calendar (a flight, a train, a hotel, days somewhere) and while you travel (charging on a network that is not one of your usual places). The battery panel has **Care**, **Full once** (until you next head off) and **Always full**. A gentle card at 20% says it is a good moment to plug in.
- **The keyring asks in Kūhaku's words.** When your saved passwords are locked (Kūhaku logs in by itself, so they stay locked until something needs one), the password is asked on Kūhaku's dark screen with the red line, not in GNOME's grey dialog. The password travels to the keyring encrypted, as before. Unlocking the screen with your password now opens them too, so most days nothing asks at all.
- **A way out if the home screen freezes.** It restarts itself after about 20 seconds without answering, and **Ctrl+Alt+Backspace** restarts it at once. Open apps are not touched.

### Changed
- Kūhaku no longer ships media formats covered by patents in some countries (H.264, H.265, AAC and others: the GStreamer bad, ugly and libav plugins). You add them yourself if you choose, with **More video formats** in the installer or **Settings → Updates → Video formats**. Computers that already have them keep them. Without them, screen recordings are saved as WebM (VP8) instead of MP4.
- Mado runs on a newer engine: Qt WebEngine 6.10 from Debian's backports (Chromium 134 with security fixes to Chromium 144), up from 6.8 (Chromium 122). The package pins only this engine to backports, and unattended upgrades now include backports so its fixes arrive by themselves.
- Claude is told the real system it runs on (read from the system), not "Linux Mint".

### Fixed
- Opening the calendar with a large Google Calendar connected (a busy work calendar) froze the whole screen for many seconds, long enough for the window manager to offer to force-quit Kūhaku. Feeds are now read once per download, in a separate low-priority process, and the panel opens at once.
- The calendar panel shows calendars connected while it was closed, and no longer reopens on a half-filled "paste the address" form.
- A calendar's name is read from the feed's header, so connecting one is quick too.
- Mado and the other apps stay quiet in the log about settings and saved tabs that do not exist yet.

## 0.4.0 — 2026-11-14

### New
- **Kūhaku's eye.** On request, Claude can look through the phone's camera: a small page served only on this computer and shared to your own devices with Tailscale (`kuhaku-eye.py setup`). It takes a picture only when asked.
- Night follows the sun: the auto theme turns dark at sunset and light at sunrise, from the configured place or the time zone, instead of fixed hours.

### Fixed
- Finger unlock accepts every enrolled finger, not only the first, and asks the reader anew after sleep.
- The bar steps away when the app in front is fullscreen; Spotify fills the screen like the other apps.
- Websites in Mado get a white canvas at night, as their makers expect, instead of Kūhaku's dark one.
- Battery power is read on batteries that report energy rather than charge (`power_now`).
- Tegami takes a letter with a malformed date in its stride.
- The logs stay quiet about settings files that do not exist yet (a first run is not a fault), so real faults stand out.
- The Bluetooth panel no longer shows a MacBook-only hint on other computers.
- The screenshot keys work again: the home screen's command line is reopened if it goes missing, and one bad command no longer stops it.
- The volume card comes back after the sound server restarts (after sleep or a new headset).
- The charging bolt shows beside the battery on the home screen when plugged in.
- Right-click menus in Tegami and Mado wear Kūhaku's look and stay readable at night.
- Notices from the power manager and apps appear in Kūhaku's look.
- The volume and brightness display no longer logs a fault on every check on computers without a battery or backlight.
- Tsukuru ignores a new-file request when no project is open, instead of failing.

### Changed
- Settings is divided into categories: a quiet list on the left, one category at a time.
- The Print key (between AltGr and Ctrl on ThinkPads) picks a part of the screen; Shift+Print takes it all, Ctrl+Print copies a part.
- Sound outputs have plain names ("Laptop speakers", "Screen 1"), and sockets with nothing plugged in are hidden.
- On battery the computer switches to power saver by itself; plugged in, the mode chosen before comes back.

### Removed
- Face unlock. A flat picture from the infrared camera, without depth or liveness, can be fooled by a photo; fingers and the password remain.

### For developers
- Every shell script passes ShellCheck, in `dev/check` and on GitHub. Paths are quoted throughout (the install scripts broke on a folder with a space); the few places that split words on purpose say so.
- No Python file is over 1,000 lines: mail's core, its assistant, Miru, Mado, Tsukuru, the touch keyboard and the gestures are divided by subject (see ARCHITECTURE.md, "The apps, file by file").
- Every Python file is type-checked by mypy (was five). The home screen's parts declare what they share in `kuhaku_base.Home`.
- Licenses are checked: `tests/test_licenses.py` keeps every bundled library and vendored folder listed in `THIRD_PARTY_NOTICES.md`, with its version and license text, under an allowed license. CodeMirror and WirePlumber now ship their license texts; the GPL text the LGPL libraries build on is in `lib/LICENSES/`.
- GitHub: issue forms, a pull request checklist, `SECURITY.md` with private reporting, Dependabot for the CI actions, and main protected from deletion and force-pushes.

## 0.3.0 — 2026-11-12

### New
- **Dropbox and Google Drive in Miru (Kumo).** Sign in from Miru, tick the folders to keep on this computer; only those are copied, and kept the same both ways with `rclone bisync`. Several accounts of each.
- **Claude's safety net (`kuhaku-guard.py`).** A Claude Code hook that stops only what cannot be undone or would send secrets away — wiping disks, deleting whole folders outright (they go to the Trash instead), force-pushing main, sending keys or cookies — whoever asked, including text hidden in a page or email.
- Voice conversation on the home screen; the microphone can talk with Claude or dictate offline (Whisper, best model for the computer).
- ThinkPad Fn keys, notifications panel, microphone mute, the lid while Claude works.
- Battery shows a bolt while plugged in; the sign-in window closes itself once signed in.

### Fixed
- The computer could fall asleep while Claude worked (`keepawake` lost its power-manager call).
- The guard could be bypassed with `sudo -u`, `nice -n` or `bash -c`, and missed the whole `~/.ssh` folder and `/dev/tcp`; harmless key commands were taken for sending keys.
- Miru: a cloud folder did not refresh after a sync; copying a folder named like `v1.0` gave `v1 2.0`.
- Adding a second account of the same kind returned one that was never listed.
- Password screens stay dark in daytime; Tegami's buttons are readable at night.

### For developers
- `dev/check`: ruff format and lint, mypy on the core modules, 208 unit tests, a script-error check of every page, and 19 UI tests that click through the pages and compare screenshots. Runs before every commit and on GitHub Actions.
- `dev/install`: the project is the only place Kūhaku changes; installing is one step and never overwrites changes made in the running copy (`--adopt` brings them back).
- Errors are never swallowed silently: `kuhaku_log.report()` writes each fault once to `~/.local/state/kuhaku/logs/`.
- Large files divided by subject: the home screen (`kuhaku_config`, `kuhaku_claude`, `kuhaku_panels`, `kuhaku_voice`, `kuhaku_settings`, `kuhaku_system`), its page (`home/`), Miru's page, the touch keyboard (`tablet_*`), mail (`tegami_store`, `tegami_sync`). Messages from the pages go through lookup tables.
- `ARCHITECTURE.md`, `CONTRIBUTING.md`, this changelog.

## 0.2.3 and earlier

See the git history (`git log v0.2.3`).
