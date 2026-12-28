#!/usr/bin/env python3
"""How fast the network is: measured when you join one, shown in one quiet card and under Wi-Fi.

Down, up and the delay, against Cloudflare's public speed test (speed.cloudflare.com), which sees
what any website sees: this computer's address on the internet. Nothing else is sent. A test takes
a few seconds; on a phone's hotspot, or any network you pay for by the amount, it moves only a few
megabytes. A network is measured again on joining only after six hours, so waking the computer does
not start a test each time. The switch is Settings -> Privacy (desktop.json); it is off until chosen.

    kuhaku-speed.py watch      kuhaku-session runs it; it hears NetworkManager, it does not poll
    kuhaku-speed.py test       measure now, keep the result, print every network's last one as JSON
    kuhaku-speed.py show       print them without measuring
"""

import http.client
import json
import socket
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

from kuhaku_log import report

STATE = Path.home() / ".local/state/kuhaku"
RESULTS = STATE / "speed.json"  # by connection uuid: name, down, up (Mbit/s), ms, at
HOTSPOTS = STATE / "hotspots.json"  # kuhaku-hotspot.py's: networks that proved to be phones
DESKTOP = Path.home() / ".config/kuhaku/desktop.json"
HOST = "speed.cloudflare.com"
HEADERS = {"User-Agent": "Mozilla/5.0"}
AGAIN = 6 * 3600
SETTLE = 12  # seconds after joining: the network watch and the apps go first
SECONDS = 5  # the longest one direction may take
MB = 1_000_000
FULL = {"down": 40 * MB, "up": 15 * MB}
SPARE = {"down": 4 * MB, "up": 1 * MB}  # a phone's data
NM = "org.freedesktop.NetworkManager"
ROOT = "/org/freedesktop/NetworkManager"
ONLINE = 4  # NetworkManager's connectivity: the internet answers (not a hotel's sign-in page)
FIRST = 250_000  # the first upload, to learn how much to send


def switched_on():
    try:
        return bool((json.loads(DESKTOP.read_text()).get("privacy") or {}).get("speedtest", 0))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        report()
        return False


def load(path, empty):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return empty
    except (OSError, ValueError):
        report()
        return empty


def keep(uuid, result):
    results = load(RESULTS, {})
    results[uuid] = result
    newest = sorted(results.items(), key=lambda kv: -kv[1]["at"])[:50]
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    tmp = RESULTS.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(newest)))
    tmp.replace(RESULTS)


def due(uuid, results, now):
    return now - results.get(uuid, {}).get("at", float("-inf")) >= AGAIN


# --- measuring ---------------------------------------------------------------------------------
def rate(marks):
    """Mbit/s from (seconds, bytes so far) marks. The first fifth, while the line gets up to speed, is left out."""
    if len(marks) < 2:
        return None
    total = marks[-1][1]
    first = next(m for m in marks if m[1] >= total / 5)
    if first[0] >= marks[-1][0]:
        first = marks[0]
    took = marks[-1][0] - first[0]
    return (total - first[1]) * 8 / took / 1e6 if took > 0 else None


def delay():
    times = []
    for _ in range(5):
        start = time.monotonic()
        with socket.create_connection((HOST, 443), timeout=5):
            times.append(time.monotonic() - start)
    return statistics.median(times[1:]) * 1000  # the first also looked the name up


def down(most):
    con = http.client.HTTPSConnection(HOST, timeout=8)
    try:
        con.request("GET", f"/__down?bytes={most}", headers=HEADERS)
        r = con.getresponse()
        if r.status != 200:
            raise OSError(f"speed test: status {r.status}")
        start, got = time.monotonic(), 0
        marks = [(0.0, 0)]
        while chunk := r.read1(65536):
            got += len(chunk)
            marks.append((time.monotonic() - start, got))
            if marks[-1][0] > SECONDS:
                break
        return rate(marks)
    finally:
        con.close()


def up(most):
    """A small piece first; then as much as should take two seconds, on the same connection."""
    con = http.client.HTTPSConnection(HOST, timeout=15)
    try:
        con.connect()

        def send(size):
            start = time.monotonic()
            con.request("POST", "/__up", body=bytes(size), headers=HEADERS)
            r = con.getresponse()
            r.read()
            if r.status != 200:
                raise OSError(f"speed test: status {r.status}")
            return size / (time.monotonic() - start)

        speed = send(FIRST)
        size = int(min(most - FIRST, speed * 2))
        if size > FIRST:
            speed = send(size)
        return speed * 8 / 1e6
    finally:
        con.close()


def network():
    """The network the internet comes through: uuid, name, whether its data is precious; None when offline."""
    from gi.repository import Gio, GLib

    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)

    def get(path, iface, prop):
        args = GLib.Variant("(ss)", (iface, prop))
        return bus.call_sync(
            NM, path, "org.freedesktop.DBus.Properties", "Get", args, None, Gio.DBusCallFlags.NONE, 5000, None
        ).unpack()[0]

    try:
        active = get(ROOT, NM, "PrimaryConnection")
        if active == "/" or get(ROOT, NM, "Connectivity") != ONLINE:
            return None
        uuid = get(active, NM + ".Connection.Active", "Uuid")
        return {
            "uuid": uuid,
            "name": get(active, NM + ".Connection.Active", "Id"),
            "spare": get(ROOT, NM, "Metered") in (1, 3) or uuid in load(HOTSPOTS, []),
        }
    except GLib.Error:
        return None  # it went away while asking, or no NetworkManager


def measure(net):
    """The result, kept; None when the line failed or the network changed meanwhile."""
    most = SPARE if net["spare"] else FULL
    try:
        ms, d, u = delay(), down(most["down"]), up(most["up"])
    except (OSError, http.client.HTTPException):
        return None  # offline, or a network that does not let the test through: not a fault
    after = network()
    if d is None or not after or after["uuid"] != net["uuid"]:
        return None
    result = {"name": net["name"], "down": round(d, 1), "up": round(u, 1), "ms": round(ms), "at": time.time()}
    keep(net["uuid"], result)
    return result


# --- telling -----------------------------------------------------------------------------------
def number(mbit):
    return f"{mbit:.0f}" if mbit >= 10 else f"{mbit:.1f}"


def words(r):
    return f"{number(r['down'])} Mbit/s down, {number(r['up'])} up, {r['ms']} ms delay."


def tell(r):
    try:
        subprocess.run(
            ["notify-send", "-a", "Network speed", "-u", "low", "-e", r["name"], words(r)], timeout=10, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        report()


# --- the watch ---------------------------------------------------------------------------------
def watch():
    from gi.repository import Gio, GLib

    st = {"timer": 0, "busy": False}

    def work():
        try:
            net = network()
            if net and switched_on() and due(net["uuid"], load(RESULTS, {}), time.time()):
                result = measure(net)
                if result:
                    tell(result)
        except Exception:
            report()
        finally:
            st["busy"] = False

    def go():
        st["timer"] = 0
        if st["busy"]:
            soon()  # a test under way: look again after it
        else:
            st["busy"] = True
            threading.Thread(target=work, daemon=True).start()
        return False

    def soon():
        if st["timer"]:
            GLib.source_remove(st["timer"])
        st["timer"] = GLib.timeout_add_seconds(SETTLE, go)

    def changed(_c, _s, _p, _i, _m, params):
        if {"PrimaryConnection", "Connectivity"} & set(params.unpack()[1]):
            soon()

    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    bus.signal_subscribe(
        NM, "org.freedesktop.DBus.Properties", "PropertiesChanged", ROOT, None, Gio.DBusSignalFlags.NONE, changed
    )
    soon()
    GLib.MainLoop().run()


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "watch":
        watch()
    elif cmd in ("test", "show"):
        net = network() if cmd == "test" else None
        failed = cmd == "test" and not (net and measure(net))
        print(json.dumps({"networks": list(load(RESULTS, {}).values()), "failed": failed}, ensure_ascii=False))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
