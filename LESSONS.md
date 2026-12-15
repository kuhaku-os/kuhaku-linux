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
