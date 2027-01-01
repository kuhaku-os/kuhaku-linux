"""Mado's engine: Debian's own Chromium, kept current by Debian's security updates.

This finds Chromium, prepares Mado's profile for it (quiet defaults, nothing of Chromium's own
bars), carries the sign-ins of the earlier Qt WebEngine Mado over once, writes Mado's small
extension (the tracker list, YouTube in H.264) and starts Chromium with its DevTools on a pipe,
held by browser_line.py for Mado and for Claude; no port is open.
"""

import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from kuhaku_log import report  # faults go to the log instead of vanishing

HOME = Path.home()
DATA = Path(os.environ.get("KUHAKU_MADO_DATA") or HOME / ".local/share/kuhaku/mado-chromium")
PROFILE = DATA / "chromium"  # Chromium's user data; the Qt WebEngine Mado kept its files in DATA itself
EXTENSION = DATA / "extension"
# The ad blocker: uBlock Origin Lite (GPLv3, github.com/uBlockOrigin/uBOL-home), a pinned release
# checked by its hash, fetched once in the background; Chromium loads it from its next start.
# To update: change both lines (the hash is `sha256sum` of the release's .chromium.zip).
BLOCKER_VERSION = "2026.1214.1444"
BLOCKER_SHA256 = "44d797ceb216896ee5bc61534f04fea7c147ab64b6fc216883499e92000c8fda"
BLOCKER = DATA / f"ublock-lite-{BLOCKER_VERSION}"
BLOCKER_URL = (
    "https://github.com/uBlockOrigin/uBOL-home/releases/download/"
    f"{BLOCKER_VERSION}/uBOLite_{BLOCKER_VERSION}.chromium.zip"
)
DOWNLOADS = HOME / "Downloads"
PIPE = "--remote-debugging-pipe"  # DevTools on file descriptors 3 (commands) and 4 (answers)
HERE = Path(__file__).resolve().parent

# What the Qt WebEngine Mado kept that Chromium reads as its own: cookies (stored in the clear
# there, which Chromium still reads), site storage and service workers. Copied once, never moved,
# so the older Mado keeps working as the fallback.
CARRIED = (
    "Cookies",
    "Local Storage",
    "Session Storage",
    "IndexedDB",
    "Service Worker",
    "WebStorage",
    "Network Persistent State",
    "TransportSecurity",
    "Favicons",
    "History",
)

# Chromium's own bars sit above the screen, so nothing of them may need to be seen: no bookmarks
# bar, no translate or password bubbles, no first-run pages. Downloads go to ~/Downloads unasked.
PREFS = {
    "browser": {"custom_chrome_frame": False, "show_home_button": False, "has_seen_welcome_page": True},
    "bookmark_bar": {"show_on_all_tabs": False},
    "download": {"default_directory": str(DOWNLOADS), "prompt_for_download": False, "directory_upgrade": True},
    "download_bubble": {"partial_view_enabled": False},  # Mado's bar tells of downloads
    "savefile": {"default_directory": str(DOWNLOADS)},
    "credentials_enable_service": False,
    "profile": {
        "password_manager_enabled": False,
        "exit_type": "Normal",
        "exited_cleanly": True,
        # Notifications: yes. Location: no. The rest each site asks for.
        "default_content_setting_values": {"notifications": 1, "geolocation": 2},
    },
    "autofill": {"profile_enabled": False, "credit_card_enabled": False},
    "translate": {"enabled": False},
    # Chromium's own Google sign-in and sync have no place in Mado (signing in to sites still works).
    "signin": {"allowed": False},
    "search": {"suggest_enabled": False},
    "session": {"restore_on_startup": 5},
    "webkit": {"webprefs": {"fonts": {"standard": {"Zyyy": "Inter"}, "sansserif": {"Zyyy": "Inter"}}}},
    # Developer tools open under the page, as Mado always had them.
    "devtools": {"preferences": {"currentDockState": '"bottom"'}},
}


TRUSTED = HOME / ".config/kuhaku/mado-certificates.json"  # host -> PEM of a device the user trusted


def _der_items(data, at, end):
    """The (start, header length, length) of each DER element between at and end."""
    while at < end:
        n, h = data[at + 1], 2
        if n & 0x80:
            k = n & 0x7F
            n, h = int.from_bytes(data[at + 2 : at + 2 + k], "big"), 2 + k
        yield at, h, n
        at += h + n


def spki_hash(pem):
    """base64(sha256(SubjectPublicKeyInfo)) of a certificate: how Chromium names a trusted key."""
    import base64
    import hashlib

    body = "".join(line for line in pem.strip().splitlines() if not line.startswith("-----"))
    der = base64.b64decode(body)
    _a, h, n = next(_der_items(der, 0, len(der)))  # Certificate
    t, th, tn = next(_der_items(der, h, h + n))  # TBSCertificate
    fields = list(_der_items(der, t + th, t + th + tn))
    if der[fields[0][0]] == 0xA0:  # [0] version
        fields = fields[1:]
    s, sh, sn = fields[5]  # serial, signature, issuer, validity, subject, subjectPublicKeyInfo
    return base64.b64encode(hashlib.sha256(der[s : s + sh + sn]).digest()).decode()


def trusted_keys():
    """The keys of the devices (routers, cameras) whose own certificate the user chose to trust."""
    try:
        pems = json.loads(TRUSTED.read_text()).values()
    except FileNotFoundError:
        return []
    except Exception:
        report()
        return []
    keys = []
    for pem in pems:
        try:
            keys.append(spki_hash(pem))
        except Exception:
            report()
    return keys


def chromium():
    """Chromium, or None when it is not installed. Debian's starter comes first: it adds Debian's
    keys for Google's safe-browsing lists, then replaces itself with Chromium (same process)."""
    for c in (os.environ.get("KUHAKU_CHROMIUM"), "/usr/bin/chromium", "/usr/lib/chromium/chromium"):
        if c and os.access(c, os.X_OK):
            return c
    return None


def extension_id(path):
    """The id Chromium gives an extension loaded from a folder (a hash of its path)."""
    import hashlib

    h = hashlib.sha256(str(path).encode()).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in h)


def merge(base, extra):
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            merge(base[k], v)
        else:
            base[k] = v
    return base


def prepare_profile():
    """Mado's settings in Chromium's profile, set again at every start (so a crash or a stray
    change never brings Chromium's own bars or bubbles back), and the old sign-ins carried once."""
    default = PROFILE / "Default"
    first = not default.exists()
    default.mkdir(parents=True, exist_ok=True)
    if first:
        carry_over(default)
    prefs_file = default / "Preferences"
    try:
        prefs = json.loads(prefs_file.read_text()) if prefs_file.exists() else {}
    except Exception:
        report()
        prefs = {}
    merge(prefs, PREFS)
    # Mado's extension works in private tabs too (Chromium keeps extensions out of them unless told).
    merge(prefs, {"extensions": {"settings": {extension_id(EXTENSION): {"incognito": True}}}})
    tmp = prefs_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(prefs))
    os.replace(tmp, prefs_file)
    savers()


def savers():
    """Chromium's two savers, browser-wide settings in Local State, each set only where unset.
    Energy saver: on battery, background pages' timers slowed and frames at 30 a second, so a busy
    page left open in another tab does not empty the battery (2 = whenever unplugged).
    Memory saver: a tab left unseen for a while sleeps and gives its memory back; it loads again
    when shown (2 = on, aggressiveness 1 = Chromium's balanced middle)."""
    path = PROFILE / "Local State"
    try:
        state = json.loads(path.read_text()) if path.exists() else {}
        tuning = state.setdefault("performance_tuning", {})
        wanted = {"battery_saver_mode": {"state": 2}, "high_efficiency_mode": {"state": 2, "aggressiveness": 1}}
        changed = False
        for name, values in wanted.items():
            part = tuning.setdefault(name, {})
            for k, v in values.items():
                if k not in part:
                    part[k] = v
                    changed = True
        if not changed:
            return
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        os.replace(tmp, path)
    except Exception:
        report()


def carry_over(default):
    """The Qt WebEngine Mado's sign-ins and site data into Chromium's new profile (copies)."""
    for name in CARRIED:
        src = DATA / name
        if not src.exists():
            continue
        try:
            if src.is_dir():
                # Service workers' caches are only caches: they fill again, and would double the copy.
                skip = shutil.ignore_patterns("CacheStorage")
                shutil.copytree(src, default / name, dirs_exist_ok=True, ignore=skip)
            else:
                shutil.copy2(src, default / name)
        except Exception:
            report()


def write_extension(blocked, h264_script):
    """Mado's extension, written from the lists in browser_web so they live in one place."""
    EXTENSION.mkdir(parents=True, exist_ok=True)
    manifest = {
        "manifest_version": 3,
        "name": "Mado",
        "version": "1.0",
        "description": "Kūhaku's browser: trackers stopped, YouTube in H.264.",
        "permissions": ["declarativeNetRequest"],
        "host_permissions": ["<all_urls>"],
        "declarative_net_request": {"rule_resources": [{"id": "quiet", "enabled": True, "path": "rules.json"}]},
        "content_scripts": [
            {
                "matches": ["https://*.youtube.com/*", "https://*.youtube-nocookie.com/*"],
                "js": ["h264.js"],
                "run_at": "document_start",
                "world": "MAIN",
                "all_frames": True,
            }
        ],
    }
    # Third-party requests to ad and tracking hosts never leave the computer (as Quiet did).
    rules = [
        {
            "id": 1,
            "priority": 1,
            "action": {"type": "block"},
            "condition": {
                "requestDomains": list(blocked),
                "excludedInitiatorDomains": list(blocked),
                "domainType": "thirdParty",
            },
        }
    ]
    files = {
        "manifest.json": json.dumps(manifest, indent=1),
        "rules.json": json.dumps(rules, indent=1),
        "h264.js": h264_script,
    }
    for name, text in files.items():
        p = EXTENSION / name
        if not p.exists() or p.read_text() != text:
            p.write_text(text)


def blocker():
    """The ad blocker's folder when it is in place; otherwise None, and it is fetched in its own
    process (Mado's window never waits on the network). Older versions are cleared away."""
    if (BLOCKER / "manifest.json").exists():
        for old in DATA.glob("ublock-lite-*"):
            if old != BLOCKER and not old.name.endswith(".part"):
                shutil.rmtree(old, ignore_errors=True)
        return BLOCKER
    try:
        subprocess.Popen(
            ["python3", str(Path(__file__).resolve()), "fetch-blocker"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        report()
    return None


def fetch_blocker():
    """Download the pinned release, check its hash, unpack it beside and move it into place whole."""
    import hashlib
    import io
    import urllib.request
    import zipfile

    if (BLOCKER / "manifest.json").exists():
        return
    req = urllib.request.Request(BLOCKER_URL, headers={"User-Agent": "Mado"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != BLOCKER_SHA256:
        raise ValueError("ad blocker download does not match its hash")
    part = BLOCKER.with_name(BLOCKER.name + ".part")
    shutil.rmtree(part, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in z.namelist():
            target = (part / name).resolve()
            if not str(target).startswith(str(part.resolve()) + os.sep):
                raise ValueError("unsafe path in ad blocker archive")
        z.extractall(part)
    os.replace(part, BLOCKER)


def flags(width, height, x, y):
    """Chromium's command line for Mado (without the first address)."""
    return [
        f"--user-data-dir={PROFILE}",
        PIPE,
        # With the pipe Chromium tells every page that a program drives it (navigator.webdriver),
        # and human checks then never let the person through. A person drives Mado.
        "--disable-blink-features=AutomationControlled",
        "--no-first-run",
        "--no-default-browser-check",
        "--hide-crash-restore-bubble",
        "--disable-search-engine-choice-screen",
        "--class=browser.py",
        # Cookies stay readable as they were in the Qt WebEngine Mado; a locked keyring at an
        # automatic login would otherwise lock every sign-in out.
        "--password-store=basic",
        f"--load-extension={','.join(str(e) for e in (EXTENSION, blocker()) if e)}",
        # The Core M decodes H.264 in hardware (VA-API); one renderer per site keeps memory down.
        "--enable-features=VaapiVideoDecoder,VaapiVideoDecodeLinuxGL,VaapiIgnoreDriverChecks",
        "--ignore-gpu-blocklist",
        "--enable-gpu-rasterization",
        "--process-per-site",
        *([f"--ignore-certificate-errors-spki-list={','.join(trusted_keys())}"] if trusted_keys() else []),
        f"--window-position={x},{y}",
        f"--window-size={width},{height}",
    ]


def start(width, height, x, y):
    """Chromium, started without a window (Mado opens the real tabs itself, so its scripts are in
    place before any page runs)."""
    exe = chromium()
    if not exe:
        raise FileNotFoundError("chromium")
    end_older()
    prepare_profile()
    # No window of its own: Mado opens its tabs' window, and Chromium stays running with none,
    # so a closed Mado can come back at once.
    cmd = [exe, *flags(width, height, x, y), "--no-startup-window"]
    return on_a_line(cmd)


def on_a_line(cmd):
    """Start Chromium with a pipe for its DevTools, and the program that holds the other end."""
    quiet: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    # Numbers well above 3 and 4, so putting them there never treads on one another.
    ends = []
    for fd in (*os.pipe(), *os.pipe()):
        ends.append(fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 20))
        os.close(fd)
    commands_out, commands_in, answers_out, answers_in = ends
    try:
        # bash gives Chromium its two ends as 3 and 4 and becomes it: the same process, so Mado
        # still sees how Chromium itself ends.
        give = f'exec "$@" 3<&{commands_out} 4>&{answers_in} {commands_out}<&- {answers_in}>&-'
        proc = subprocess.Popen(["bash", "-c", give, "mado", *cmd], pass_fds=(commands_out, answers_in), **quiet)
        subprocess.Popen(
            [sys.executable, str(HERE / "browser_line.py"), "hold", str(answers_out), str(commands_in)],
            pass_fds=(answers_out, commands_in),
            start_new_session=True,  # it outlives a Mado that crashed, as Chromium does
            **quiet,
        )
    finally:
        for fd in ends:
            os.close(fd)
    return proc


def end_older():
    """A Chromium left by a Mado from before the line, its port open: ended, or it would keep the profile."""
    old = running("--remote-debugging-port=")
    if old:
        old.terminate()
        end = time.monotonic() + 8
        while old.poll() is None and time.monotonic() < end:
            time.sleep(0.1)


class Running:
    """Mado's Chromium, already running when Mado starts: left by a Mado that ended without it
    (a crash). Mado takes it over, tabs and all, instead of starting a second one."""

    def __init__(self, pid):
        self.pid = pid
        self.returncode = None

    def poll(self):
        try:
            os.kill(self.pid, 0)
        except ProcessLookupError:
            self.returncode = 0  # not Mado's child: how it ended is not known
        except PermissionError:
            pass
        return self.returncode

    def terminate(self):
        self._signal(15)

    def kill(self):
        self._signal(9)

    def _signal(self, sig):
        try:
            os.kill(self.pid, sig)
        except ProcessLookupError:
            pass


def running(how=PIPE):
    """Mado's Chromium (its profile, its DevTools on a pipe) when one is already running, else None."""
    want = (f"--user-data-dir={PROFILE} ".encode(), f" {how}".encode())
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            if d.stat().st_uid != os.getuid():
                continue  # another person's: never adopted, never driven
            # Chromium rewrites its own title: the arguments may be one line with spaces.
            line = (d / "cmdline").read_bytes().replace(b"\0", b" ")
        except OSError:
            continue  # gone meanwhile, or not ours to read
        if all(w in line + b" " for w in want) and b" --type=" not in line:
            return Running(int(d.name))
    return None


if __name__ == "__main__":
    import sys

    if sys.argv[1:] == ["fetch-blocker"]:
        try:
            fetch_blocker()
        except Exception:
            report()
