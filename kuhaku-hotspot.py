#!/usr/bin/env python3
"""Kūhaku finds your phone's hotspot again quickly.

NetworkManager looks for networks less and less often while nothing is found, up to two minutes
apart, and a phone shows its hotspot only for a short while; the two easily miss each other.
So when the Wi-Fi is lost, or the computer wakes, and you have used a phone's hotspot before, this
looks often for a few minutes, asking for the hotspot by name, then ever more rarely, then stops.
NetworkManager connects by itself once it sees a network it knows; if it has given up on the
hotspot after failed tries, this asks it to try again (a few times, never endlessly).

It only listens (D-Bus) while the Wi-Fi is connected, off, or disconnected by you. Only hotspots
are asked for by name: the names of your other networks are never sent into the air.

    kuhaku-hotspot.py watch      kuhaku-session runs it
    kuhaku-hotspot.py list       the saved networks taken for a phone's hotspot
"""

import json
import re
import sys
from pathlib import Path

from gi.repository import Gio, GLib

from kuhaku_log import report

LEARNED = Path.home() / ".local/state/kuhaku/hotspots.json"  # uuids of networks that proved to be phones
NM = "org.freedesktop.NetworkManager"
ROOT = "/org/freedesktop/NetworkManager"
DEVICE = NM + ".Device"
WIRELESS = DEVICE + ".Wireless"
WIFI = 2  # the device type
UNAVAILABLE, DISCONNECTED, CONNECTED = 20, 30, 100  # device states; between the last two it is connecting
BY_YOU = 39  # the state's reason: you disconnected it yourself
METERED_GUESS = 3  # NetworkManager recognised an Android phone
IPHONE_GATEWAY = "172.20.10.1"  # every iPhone and iPad hotspot
NAMES = re.compile(r"iphone|ipad|android|galaxy|pixel|hotspot", re.I)
MAX_NAMES = 8  # how many names one scan may ask for (cards take few)
TRIES = 3  # times to ask for a hotspot NetworkManager left alone, per search


def pause(elapsed):
    """Seconds until the next look, `elapsed` seconds into a search; None when it is over."""
    if elapsed < 15:
        return 4
    if elapsed < 180:
        return 10
    if elapsed < 1200:
        return 30
    return None


def is_phone(gateway, metered):
    return gateway == IPHONE_GATEWAY or metered == METERED_GUESS


def hotspots(saved, learned):
    """The saved networks that are a phone's: seen to be one, or named like one. Those you
    keep from connecting by themselves are left alone."""
    return [c for c in saved if c["auto"] and (c["uuid"] in learned or NAMES.search(c["name"]))][:MAX_NAMES]


class Search:
    """When to look: told each state of the Wi-Fi, says whether to start, stop or carry on."""

    def __init__(self):
        self.was_up = self.by_you = False

    def state(self, new, old, reason):
        if reason == BY_YOU:
            self.by_you = True
        if new == CONNECTED:
            self.was_up, self.by_you = True, False
            return "stop"
        if new <= UNAVAILABLE:
            self.by_you = False  # switched off, or asleep: afterwards it may connect again
            return "stop"
        if new != DISCONNECTED:
            return None
        lost, self.was_up = self.was_up, False
        if self.by_you:
            return "stop"
        return "start" if lost or old <= UNAVAILABLE else None  # a failed try goes on with the same search


class Wifi:
    """One Wi-Fi card."""

    def __init__(self, bus, path):
        self.bus, self.path = bus, path
        self.search = Search()
        self.timer = 0
        self.began = 0.0
        self.tries = 0
        self.seen = False
        self.sub = bus.signal_subscribe(NM, DEVICE, "StateChanged", path, None, Gio.DBusSignalFlags.NONE, self.changed)
        self.told(self.get(path, DEVICE, "State"), 0, 0)

    # --- NetworkManager ---
    def call(self, path, iface, method, args=None):
        r = self.bus.call_sync(NM, path, iface, method, args, None, Gio.DBusCallFlags.NONE, 5000, None)
        return r.unpack()

    def get(self, path, iface, prop):
        return self.call(path, "org.freedesktop.DBus.Properties", "Get", GLib.Variant("(ss)", (iface, prop)))[0]

    def saved(self):
        out = []
        for path in self.call(ROOT + "/Settings", NM + ".Settings", "ListConnections")[0]:
            try:
                c = self.call(path, NM + ".Settings.Connection", "GetSettings")[0]
            except GLib.Error:
                continue  # forgotten just now
            if "802-11-wireless" in c:
                ssid = bytes(c["802-11-wireless"].get("ssid", b""))
                out.append(
                    {
                        "path": path,
                        "uuid": c["connection"]["uuid"],
                        "auto": c["connection"].get("autoconnect", True),
                        "ssid": ssid,
                        "name": ssid.decode("utf-8", "replace"),
                    }
                )
        return out

    def in_sight(self):
        names = set()
        for ap in self.get(self.path, WIRELESS, "AccessPoints"):
            try:
                names.add(bytes(self.get(ap, NM + ".AccessPoint", "Ssid")))
            except GLib.Error:
                continue  # gone since the list was made
        return names

    # --- searching ---
    def changed(self, _c, _s, _p, _i, _m, params):
        try:
            self.told(*params.unpack())
        except Exception:
            report()

    def told(self, new, old, reason):
        what = self.search.state(new, old, reason)
        if what:
            self.stop()
        if what == "start":
            self.began, self.tries, self.seen = GLib.get_monotonic_time() / 1e6, 0, False
            self.timer = GLib.timeout_add_seconds(1, self.look)
        if new == CONNECTED:
            self.learn()

    def stop(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def look(self):
        self.timer = 0
        try:
            phones = hotspots(self.saved(), learned())
            if phones and self.get(self.path, DEVICE, "State") == DISCONNECTED:
                self.nudge(phones)
        except GLib.Error:
            report()
            phones = []
        wait = pause(GLib.get_monotonic_time() / 1e6 - self.began) if phones else None
        if wait:
            self.timer = GLib.timeout_add_seconds(wait, self.look)
        return False

    def nudge(self, phones):
        """Look again; or, when a hotspot was already in sight last time and is still left alone, ask for it."""
        names = self.in_sight()
        here = [p for p in phones if p["ssid"] in names]
        if here and self.seen and self.tries < TRIES:
            self.tries += 1
            self.seen = False
            args = GLib.Variant("(ooo)", (here[0]["path"], self.path, "/"))
            self.call(ROOT, NM, "ActivateConnection", args)
            return
        self.seen = bool(here)
        ask = [p["ssid"] for p in phones] + [b""]  # the empty name: everyone else, as usual
        try:
            self.call(
                self.path, WIRELESS, "RequestScan", GLib.Variant("(a{sv})", ({"ssids": GLib.Variant("aay", ask)},))
            )
        except GLib.Error as e:
            if "NotAllowed" not in (Gio.DBusError.get_remote_error(e) or ""):
                raise
            # it is looking already: the next look will do

    def learn(self):
        """Connected: remember whether this network is a phone, whatever its name."""
        ip4 = self.get(self.path, DEVICE, "Ip4Config")
        gateway = self.get(ip4, NM + ".IP4Config", "Gateway") if ip4 != "/" else ""
        active = self.get(self.path, DEVICE, "ActiveConnection")
        if active == "/" or not is_phone(gateway, self.get(self.path, DEVICE, "Metered")):
            return
        uuid, known = self.get(active, NM + ".Connection.Active", "Uuid"), learned()
        if uuid not in known:
            LEARNED.parent.mkdir(parents=True, exist_ok=True)
            tmp = LEARNED.with_suffix(".tmp")
            tmp.write_text(json.dumps([*known, uuid]))
            tmp.replace(LEARNED)


def learned():
    try:
        return json.loads(LEARNED.read_text())
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        report()
        return []


def cards(bus):
    def get(path, iface, prop):
        args = GLib.Variant("(ss)", (iface, prop))
        return bus.call_sync(
            NM, path, "org.freedesktop.DBus.Properties", "Get", args, None, Gio.DBusCallFlags.NONE, 5000, None
        ).unpack()[0]

    return [d for d in get(ROOT, NM, "Devices") if get(d, DEVICE, "DeviceType") == WIFI]


def watch():
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    wifis: dict[str, Wifi] = {}

    def refresh(*_):
        """At the start, and when a card comes or goes or NetworkManager itself restarts."""
        try:
            now = cards(bus)
            for path in [p for p in wifis if p not in now]:
                gone = wifis.pop(path)
                gone.stop()
                bus.signal_unsubscribe(gone.sub)
            for path in now:
                if path not in wifis:
                    wifis[path] = Wifi(bus, path)
        except GLib.Error:
            report()

    def owner(_c, _s, _p, _i, _m, params):
        if params.unpack()[2]:
            refresh()

    for signal in ("DeviceAdded", "DeviceRemoved"):
        bus.signal_subscribe(NM, NM, signal, ROOT, None, Gio.DBusSignalFlags.NONE, refresh)
    bus.signal_subscribe(
        "org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged", None, NM, Gio.DBusSignalFlags.NONE, owner
    )
    refresh()
    GLib.MainLoop().run()


def main():
    if sys.argv[1:] == ["watch"]:
        watch()
    elif sys.argv[1:] == ["list"]:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        for path in cards(bus)[:1]:
            for c in hotspots(Wifi(bus, path).saved(), learned()):
                print(c["name"])
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
