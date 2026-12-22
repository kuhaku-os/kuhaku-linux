#!/usr/bin/env python3
"""Kūhaku's network watch: how safe is the network this computer is on, and is anything odd?

It looks, it never attacks: what NetworkManager, the kernel's neighbour table, BlueZ and the
firewall already know, one secure handshake to a well-known site, and (on a network with a
password) a knock on the router's own admin doors. What a network looked like before is kept,
so a change is noticed: the router's hardware address, a weaker lock than last time, a copy of
the network's name with no password, a device paired since.

The watch hears changes instead of polling: NetworkManager (D-Bus), the neighbour table
(`ip monitor neigh`, where a spoofed router shows up) and BlueZ (D-Bus). Something worth
a look gets one quiet notice; with the AI switched on, Claude reads what was found first and says
in a sentence or two what it means. Both switches live in Settings → Privacy (desktop.json).

    kuhaku-netguard.py watch      kuhaku-session runs it; idle while the watch is off
    kuhaku-netguard.py check      check now, write the report, print it as JSON
    kuhaku-netguard.py ai         ask the AI about the last report (if it is on)
"""

import hashlib
import ipaddress
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path

from kuhaku_log import report

HERE = Path(__file__).resolve().parent
STATE = Path.home() / ".local/state/kuhaku"
REPORT = STATE / "netguard.json"
KNOWN = STATE / "netguard-known.json"  # what each network looked like, and what was told
DESKTOP = Path.home() / ".config/kuhaku/desktop.json"
FIFO = STATE / "kuhaku.fifo"
LEVELS = ("ok", "note", "warn", "alert")
FRESH = 86400  # a change (new router address, new paired device) is shown for a day
TELL_AGAIN = 86400
TLS_HOST = "www.debian.org"
ROUTER_DOORS = {23: "Telnet", 21: "FTP", 8291: "MikroTik Winbox", 8728: "MikroTik API"}
TAILNET = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
VPN_IFACES = re.compile(r"^(wg\d*|tun\d+|nordlynx|proton\w*|ppp\d+|ipsec\d*|mullvad\w*)$")


# --- the switches -----------------------------------------------------------------------------
def switches():
    """(watch on, AI on) from desktop.json's privacy section; both on unless switched off."""
    try:
        pv = json.loads(DESKTOP.read_text()).get("privacy") or {}
    except FileNotFoundError:
        pv = {}
    except Exception:
        report()
        pv = {}
    return bool(pv.get("netwatch", 1)), bool(pv.get("netwatch_ai", 1))


def run(argv, timeout=8):
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env={**os.environ, "LC_ALL": "C"})
        return r.returncode, r.stdout
    except FileNotFoundError:
        return 127, ""
    except Exception:
        report()
        return 1, ""


def load(path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default
    except Exception:
        report()
        return default


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1) + "\n")
    tmp.replace(path)


# --- looking ----------------------------------------------------------------------------------
def nm_fields(line, n):
    """One line of `nmcli -t`, split on colons that are not escaped."""
    parts = re.split(r"(?<!\\):", line)
    parts = [p.replace("\\:", ":").replace("\\\\", "\\") for p in parts]
    return (parts + [""] * n)[:n]


def default_route():
    code, out = run(["ip", "-j", "route", "show", "default"])
    try:
        routes = json.loads(out) if code == 0 and out.strip() else []
    except ValueError:
        routes = []
    routes.sort(key=lambda r: r.get("metric", 0))
    return routes[0] if routes else {}


def gather():
    """Everything the checks need, read from the computer's own tools. Slow parts have timeouts."""
    f: dict = {"at": time.time()}
    route = default_route()
    dev, gw = route.get("dev", ""), route.get("gateway", "")
    f["dev"], f["gw"] = dev, gw
    f["kind"], f["conn"] = "", ""
    if dev:
        _, out = run(["nmcli", "-t", "-f", "GENERAL.TYPE,GENERAL.CONNECTION,IP4.DNS", "device", "show", dev])
        dns = []
        for line in out.splitlines():
            k, _, v = line.partition(":")
            if k == "GENERAL.TYPE":
                f["kind"] = v
            elif k == "GENERAL.CONNECTION":
                f["conn"] = v
            elif k.startswith("IP4.DNS") and v:
                dns.append(v)
        f["dns"] = dns
    f["vpn_route"] = bool(VPN_IFACES.match(dev))
    _, out = run(["nmcli", "-t", "-f", "NAME,TYPE,ACTIVE,AUTOCONNECT", "connection", "show"])
    conns = [nm_fields(line, 4) for line in out.splitlines()]
    f["vpn_nm"] = [c[0] for c in conns if c[1] in ("vpn", "wireguard") and c[2] == "yes"]
    try:
        ifaces = os.listdir("/sys/class/net")
    except OSError:
        ifaces = []
    f["vpn_ifaces"] = sorted(i for i in ifaces if VPN_IFACES.match(i))
    # Wi-Fi: every access point in sight (from the last scan; no new scan is started here).
    f["aps"] = []
    _, out = run(["nmcli", "-t", "-f", "IN-USE,SSID,BSSID,SECURITY,SIGNAL", "device", "wifi", "list", "--rescan", "no"])
    for line in out.splitlines():
        inuse, ssid, bssid, sec, sig = nm_fields(line, 5)
        if ssid:
            f["aps"].append(
                {"on": inuse == "*", "ssid": ssid, "bssid": bssid.upper(), "sec": sec.strip(), "signal": sig}
            )
    # Saved Wi-Fi networks that join by themselves without any password.
    f["open_saved"] = []
    for name, kind, _, auto in conns[:60]:
        if kind == "802-11-wireless" and auto == "yes":
            _, km = run(["nmcli", "-g", "802-11-wireless-security.key-mgmt", "connection", "show", "id", name], 4)
            if not km.strip():
                f["open_saved"].append(name)
    # The neighbour table: who answers for which address on this network (IPv4).
    f["neigh"] = []
    if dev:
        code, out = run(["ip", "-4", "-j", "neigh", "show", "dev", dev])
        try:
            rows = json.loads(out) if code == 0 and out.strip() else []
        except ValueError:
            rows = []
        f["neigh"] = [
            {"ip": r["dst"], "mac": r["lladdr"].upper(), "state": (r.get("state") or [""])[0]}
            for r in rows
            if r.get("lladdr")
        ]
    secured = any(a["on"] and a["sec"] not in ("", "--") for a in f["aps"]) or f["kind"] == "ethernet"
    f["router_doors"] = knock(gw) if gw and secured and not f["vpn_route"] else []
    f["tls"] = tls_check() if dev else "offline"
    f["firewall"] = firewall_on()
    f["listening"] = listening()
    f["bt"] = bluetooth()
    return f


def knock(gw):
    """Which of the router's plain-text or admin doors answer (a TCP connect, nothing sent)."""
    open_ = []
    for port in ROUTER_DOORS:
        try:
            with socket.create_connection((gw, port), timeout=0.6):
                open_.append(port)
        except OSError:
            pass
    return open_


def tls_check(host=TLS_HOST):
    """One secure handshake to a well-known site: 'ok', 'bad: why' (someone in between, or a
    sign-in page), or 'unreachable'."""
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((host, 443), timeout=5) as s, ctx.wrap_socket(s, server_hostname=host):
            return "ok"
    except ssl.SSLCertVerificationError as e:
        return "bad: " + (e.verify_message or "certificate not trusted")
    except ssl.SSLError as e:
        return "bad: " + (e.reason or "handshake failed")
    except OSError:
        return "unreachable"


def firewall_on():
    code, out = run(["systemctl", "is-active", "ufw"], 4)
    try:
        conf = Path("/etc/ufw/ufw.conf").read_text()
    except OSError:
        conf = ""
    return out.strip() == "active" and "ENABLED=yes" in conf


def listening():
    """Ports open to the network: not this computer only, not Tailscale's private network."""
    _, out = run(["ss", "-H", "-tuln"])
    ports = set()
    for line in out.splitlines():
        cols = line.split()
        if len(cols) < 5:
            continue
        ip, _, port = cols[4].rpartition(":")
        ip = ip.strip("[]").split("%")[0]
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if a.is_loopback or a.is_link_local or any(a in n for n in TAILNET) or port in ("68", "546", "5353", "41641"):
            continue  # this computer only, Tailscale, DHCP and local name lookups
        if cols[1] == "UNCONN" and cols[0] == "udp" and port in ("1900", "3702"):
            continue
        ports.add(f"{cols[0]}/{port}")
    return sorted(ports)


def bluetooth():
    if not shutil.which("bluetoothctl"):
        return {"present": False}
    _, show = run(["bluetoothctl", "show"], 5)
    if "Controller" not in show:
        return {"present": False}
    _, paired = run(["bluetoothctl", "devices", "Paired"], 5)
    devices = {}
    for line in paired.splitlines():
        m = re.match(r"Device ([0-9A-F:]{17}) (.+)", line.strip())
        if m:
            devices[m.group(1)] = m.group(2)
    return {
        "present": True,
        "on": "Powered: yes" in show,
        "visible": "Discoverable: yes" in show,
        "pairable": "Pairable: yes" in show,
        "paired": devices,
    }


# --- judging ----------------------------------------------------------------------------------
def family(mac):
    """The part of an access point's address shared by one maker's radios (bytes 2–3: the first
    byte changes between a router's guest and main networks)."""
    return mac[3:8]


def network_key(f):
    current = next((a for a in f["aps"] if a["on"]), None)
    if f["kind"] == "wifi" and current:
        return "wifi:" + current["ssid"]
    return f"{f['kind'] or 'net'}:{f['conn'] or f['dev']}"


def assess(f, known, now=None):
    """The findings, worst first, and what to remember. Pure: no tools are run here."""
    now = now or time.time()
    out: list[dict] = []
    known = json.loads(json.dumps(known))  # a copy: the caller decides when it is kept
    nets = known.setdefault("networks", {})

    def add(fid, area, level, title, detail=""):
        out.append({"id": fid, "area": area, "level": level, "title": title, "detail": detail})

    vpn_on = bool(f["vpn_route"] or f["vpn_nm"] or f["vpn_ifaces"])
    current = next((a for a in f["aps"] if a["on"]), None)
    key = network_key(f)
    mem = nets.setdefault(key, {"first": now, "seen": 0})
    mem["seen"] = mem.get("seen", 0) + 1
    mem["last"] = now
    open_net = False

    # Wi-Fi ------------------------------------------------------------------------------
    if not f["dev"]:
        add("offline", "network", "ok", "Not connected", "No network, nothing to watch.")
    elif current:
        ssid, sec = current["ssid"], current["sec"]
        same = [a for a in f["aps"] if a["ssid"] == ssid]
        if sec in ("", "--"):
            open_net = True
            add(
                "wifi-open",
                "wifi",
                "note" if vpn_on else "warn",
                f"“{ssid}” has no password",
                "Anyone nearby can see traffic that is not encrypted. "
                + (
                    "The VPN is on, so yours is."
                    if vpn_on
                    else "Websites with a lock are still private; a VPN covers the rest."
                ),
            )
        elif "WEP" in sec:
            add(
                "wifi-wep",
                "wifi",
                "alert",
                f"“{ssid}” uses WEP",
                "WEP was broken long ago; it can be opened in minutes.",
            )
        elif re.fullmatch(r"WPA1?", sec):
            add(
                "wifi-wpa1",
                "wifi",
                "warn",
                f"“{ssid}” uses old WPA",
                "Its first version is weak. WPA2 or WPA3 is safe.",
            )
        else:
            add("wifi-lock", "wifi", "ok", f"“{ssid}” is locked with {sec}", "")
        weaker = [a for a in same if not a["on"] and a["sec"] in ("", "--") and not open_net]
        if weaker:
            add(
                "wifi-twin-open",
                "wifi",
                "alert",
                f"A copy of “{ssid}” with no password is nearby",
                "Someone may be pretending to be this network to catch devices that join it. Don’t join the open one.",
            )
        fams: dict[str, list[dict]] = {}
        for a in same:
            fams.setdefault(family(a["bssid"]), []).append(a)
        if len(same) >= 3 and len(fams) > 1:
            main = max(fams.values(), key=len)
            odd = [a for v in fams.values() if v is not main for a in v]
            if len(main) >= 2 * len(odd):
                mine = current in odd
                add(
                    "wifi-odd-ap",
                    "wifi",
                    "warn" if mine else "note",
                    f"{len(odd)} of the {len(same)} “{ssid}” access points look different",
                    ("You are connected to one of them. " if mine else "")
                    + "They come from another maker than the rest: a phone hotspot with the same name, or a copy. "
                    + ", ".join(a["bssid"] for a in odd[:3]),
                )
        before = mem.get("sec")
        if before and before not in ("", "--") and sec != before and strength(sec) < strength(before):
            add(
                "wifi-downgrade",
                "wifi",
                "alert",
                f"“{ssid}” is less protected than before",
                f"It used {before}, now {sec or 'no password'}. That can be a fake network with the same name.",
            )
        if not before or strength(sec) >= strength(before):
            mem["sec"] = sec
    elif f["kind"] == "ethernet":
        add("wired", "network", "ok", "Connected by cable", "")

    # The network ------------------------------------------------------------------------
    if f["dev"] and f["gw"]:
        gw_mac = next((n["mac"] for n in f["neigh"] if n["ip"] == f["gw"]), "")
        if gw_mac:
            twins = [n["ip"] for n in f["neigh"] if n["mac"] == gw_mac and n["ip"] != f["gw"]]
            if twins:
                add(
                    "arp-twin",
                    "network",
                    "alert",
                    "Another device claims the router’s address",
                    f"{', '.join(twins[:3])} answers with the router’s hardware address. "
                    "That is how someone puts themselves between you and the internet (ARP spoofing).",
                )
            macs = mem.setdefault("router", {}).setdefault(f["gw"], [])
            if macs and gw_mac not in macs:
                mem["router_changed"] = {"at": now, "was": macs[-1], "now": gw_mac}
            if gw_mac not in macs:
                macs.append(gw_mac)
                del macs[:-4]
            ch = mem.get("router_changed")
            if ch and now - ch["at"] < FRESH and ch["now"] == gw_mac:
                add(
                    "router-changed",
                    "network",
                    "warn",
                    "The router is a different device than before",
                    f"Its hardware address changed from {ch['was']} to {ch['now']}. Fine if the router was replaced; "
                    "otherwise someone may be in between.",
                )
        doors = [p for p in f["router_doors"] if p in ROUTER_DOORS]
        if 23 in doors or 21 in doors:
            add(
                "router-plain",
                "network",
                "warn",
                "The router accepts plain-text logins",
                " and ".join(ROUTER_DOORS[p] for p in doors if p in (21, 23))
                + " send passwords readably. Turn them off in the router’s settings.",
            )
        if 8291 in doors or 8728 in doors:
            add(
                "router-admin",
                "network",
                "note",
                "The router’s admin door is open to this network",
                "MikroTik’s Winbox answers from here. Make sure the router has a strong password and current firmware.",
            )
        if f["tls"].startswith("bad"):
            add(
                "tls-bad",
                "network",
                "alert",
                "Secure websites fail their check here",
                f"{TLS_HOST}: {f['tls'][5:]}. Either a sign-in page (hotel, café) is in the way, or something "
                "is reading your traffic. Don’t sign in to anything until it passes.",
            )
        elif f["tls"] == "unreachable":
            add(
                "tls-none",
                "network",
                "note",
                "The internet does not answer",
                "Maybe a sign-in page that waits for you.",
            )
        else:
            add("tls-ok", "network", "ok", "Secure websites check out", "Nothing is reading your encrypted traffic.")
        dns = f.get("dns") or []
        was = mem.get("dns")
        if dns and was and set(dns) != set(was) and not vpn_on:
            add(
                "dns-changed",
                "network",
                "note",
                "Name lookups go somewhere new",
                f"Was {', '.join(was)}, now {', '.join(dns)}.",
            )
        if dns:
            mem["dns"] = dns
        others = {n["ip"] for n in f["neigh"] if n["ip"] != f["gw"] and n["state"] in ("REACHABLE", "STALE", "DELAY")}
        if others:
            add(
                "neighbours",
                "network",
                "ok",
                f"{len(others)} other device{'s' if len(others) > 1 else ''} seen nearby",
                "",
            )
        if vpn_on:
            add("vpn-on", "network", "ok", "VPN on", ", ".join(f["vpn_nm"] or f["vpn_ifaces"]) or "")

    # This computer ----------------------------------------------------------------------
    if f["listening"] and not f["firewall"]:
        add(
            "ports-open",
            "computer",
            "warn" if open_net else "note",
            "This computer listens to the network, without a firewall",
            "Open: " + ", ".join(f["listening"][:6]) + ". Turn the firewall on in Kansei → Security.",
        )
    elif not f["firewall"]:
        add(
            "firewall-off",
            "computer",
            "warn" if open_net else "note",
            "The firewall is off",
            "Turn it on in Kansei → Security.",
        )
    else:
        add("firewall-on", "computer", "ok", "Firewall on", "Nothing from the network reaches this computer unasked.")
    if f["open_saved"]:
        names = ", ".join(f"“{n}”" for n in f["open_saved"][:4])
        add(
            "saved-open",
            "computer",
            "note",
            f"Joins {len(f['open_saved'])} open network{'s' if len(f['open_saved']) > 1 else ''} by itself",
            f"{names}. Anyone can name a network the same; forget the ones you don’t need.",
        )

    # Bluetooth --------------------------------------------------------------------------
    bt = f["bt"]
    btm = known.setdefault("bluetooth", {})
    if bt.get("present") and bt.get("on"):
        if bt["visible"]:
            add(
                "bt-visible",
                "bluetooth",
                "warn" if bt["pairable"] else "note",
                "Visible to everyone nearby",
                "Other devices can find this computer"
                + (" and ask to pair." if bt["pairable"] else ".")
                + " Fine while pairing; otherwise it should stay hidden.",
            )
        else:
            add("bt-hidden", "bluetooth", "ok", "Hidden from strangers", "")
        had = btm.get("paired")
        if had is not None:
            for mac, name in bt["paired"].items():
                if mac not in had:
                    btm.setdefault("new", {})[mac] = {"at": now, "name": name}
        for mac, n in list((btm.get("new") or {}).items()):
            if now - n["at"] < FRESH and mac in bt["paired"]:
                add(
                    f"bt-new-{mac}",
                    "bluetooth",
                    "warn",
                    f"New device paired: {n['name']}",
                    "If it isn’t yours, forget it.",
                )
            elif now - n["at"] >= FRESH or mac not in bt["paired"]:
                btm["new"].pop(mac)
        btm["paired"] = bt["paired"]
    elif bt.get("present"):
        add("bt-off", "bluetooth", "ok", "Bluetooth off", "")

    out.sort(key=lambda x: -LEVELS.index(x["level"]))
    return out, known


def strength(sec):
    sec = sec or ""
    return 4 if "WPA3" in sec else 3 if "WPA2" in sec else 2 if "WPA" in sec else 1 if "WEP" in sec else 0


HEADLINE = {
    "ok": "Nothing suspicious",
    "note": "Safe, with a thing or two to know",
    "warn": "Worth a look",
    "alert": "Something looks wrong",
}


def level_of(findings):
    return max((x["level"] for x in findings), key=LEVELS.index, default="ok")


def fingerprint(findings):
    keyed = sorted((x["id"], x["level"], x["title"]) for x in findings if x["level"] != "ok")
    return hashlib.sha1(json.dumps(keyed).encode()).hexdigest()[:12]


def check():
    """Look, judge, keep: writes the report (with the AI's last word if it still fits) and returns it."""
    facts = gather()
    known = load(KNOWN, {})
    findings, known = assess(facts, known)
    level = level_of(findings)
    rep = {
        "at": facts["at"],
        "level": level,
        "headline": HEADLINE[level],
        "network": network_key(facts).split(":", 1)[1] if facts["dev"] else "",
        "findings": findings,
        "fingerprint": fingerprint(findings),
        "watch": switches()[0],
        "ai_on": switches()[1],
    }
    old = load(REPORT, {})
    if old.get("ai") and old.get("fingerprint") == rep["fingerprint"]:
        rep["ai"] = old["ai"]
    save(KNOWN, known)
    save(REPORT, rep)
    return rep, facts


# --- the AI's word ----------------------------------------------------------------------------
AI_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "description": "One or two calm sentences: is this network safe to use now?"},
        "advice": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
    },
    "required": ["verdict", "advice"],
}
AI_PROMPT = (
    "You are the network watch of a personal Linux laptop. Below is what it saw on the network it is on "
    "now (Wi-Fi access points around, the router, the neighbour table, DNS, VPN, firewall, Bluetooth) and "
    "the findings its rules drew from that. Judge as a careful security engineer: what really matters, "
    "what is a harmless false alarm (a mesh network's many access points, a phone hotspot, a replaced "
    "router), and what the person should do, if anything. Plain words for a non-expert, no jargon without "
    "a short explanation, calm. Say so plainly when all is well. Advice: at most three short concrete steps (one sentence each), "
    "none when nothing is needed. Do not invent facts that are not below.\n\n"
)


def masked(facts):
    """What the AI is shown: the device part of hardware addresses hidden (the maker part stays)."""
    text = json.dumps(facts, indent=1, default=str)
    return re.sub(r"\b([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){2})(?::[0-9A-Fa-f]{2}){3}\b", r"\1:xx:xx:xx", text)


def ask_ai(rep, facts):
    """Claude's verdict on the report (needs a Claude account; the home one if it is Claude)."""
    import claude_accounts as accounts

    acct = accounts.pick(purpose="home")
    if accounts.kind(acct) != "claude":
        acct = next((a for a in accounts.ready() if accounts.kind(a) == "claude"), None)
    if not acct:
        return {"error": "The AI’s view needs a Claude account (Settings → AI)."}
    exe = shutil.which("claude") or str(Path.home() / ".local/bin/claude")
    facts = {k: v for k, v in facts.items() if k != "at"}
    facts["aps"] = sorted(facts.get("aps") or [], key=lambda a: -int(a.get("signal") or 0))[:25]
    prompt = (
        AI_PROMPT
        + "Findings:\n"
        + json.dumps([{k: x[k] for k in ("level", "title", "detail")} for x in rep["findings"]], indent=1)
        + "\n\nWhat it saw:\n"
        + masked(facts)
    )
    try:
        r = subprocess.run(
            [exe, "-p", "--tools", "", "--model", "sonnet", "--no-session-persistence",
             "--output-format", "json", "--json-schema", json.dumps(AI_SCHEMA)],
            input=prompt, capture_output=True, text=True, timeout=180, cwd=str(Path.home()),
            env=accounts.env(ident=acct["id"]),
        )  # fmt: skip
        out = json.loads(r.stdout or "{}")
    except FileNotFoundError:
        return {"error": "Claude Code is not on this computer yet."}
    except Exception:
        report()
        return {"error": "The AI did not answer."}
    if out.get("is_error") or not out.get("structured_output"):
        return {"error": "The AI did not answer."}
    s = out["structured_output"]
    return {"verdict": str(s.get("verdict", ""))[:600], "advice": [str(a)[:300] for a in s.get("advice", [])][:3]}


def with_ai(rep, facts):
    ai = ask_ai(rep, facts)
    ai["at"] = time.time()
    rep["ai"] = ai
    if load(REPORT, {}).get("at") == rep["at"]:
        save(REPORT, rep)
    return rep


# --- telling ----------------------------------------------------------------------------------
def to_tell(rep, known, now=None):
    """Findings worth a notice that were not told in the last day."""
    now = now or time.time()
    told = known.get("told") or {}
    return [
        x
        for x in rep["findings"]
        if x["level"] in ("warn", "alert") and now - told.get(x["id"] + "|" + x["title"], float("-inf")) >= TELL_AGAIN
    ]


def tell(rep, new):
    known = load(KNOWN, {})
    told = known.setdefault("told", {})
    now = time.time()
    for x in new:
        told[x["id"] + "|" + x["title"]] = now
    for k in [k for k, t in told.items() if now - t > 7 * 86400]:
        told.pop(k)
    save(KNOWN, known)
    worst = max(new, key=lambda x: LEVELS.index(x["level"]))
    body = (rep.get("ai") or {}).get("verdict") or worst["title"] + ". " + worst["detail"]
    if len(new) > 1 and not (rep.get("ai") or {}).get("verdict"):
        body += f" (and {len(new) - 1} more)"
    title = "Network: " + rep["headline"].lower()
    try:
        answer = subprocess.run(
            ["notify-send", "-a", "Network watch", "-u", "critical" if worst["level"] == "alert" else "normal",
             "-A", "show=Show", title, body],
            capture_output=True, text=True, timeout=3600,
        ).stdout.strip()  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return
    if answer == "show":
        show_panel()


def show_panel():
    try:
        fd = os.open(FIFO, os.O_WRONLY | os.O_NONBLOCK)
        os.write(fd, b"safety\n")
        os.close(fd)
    except OSError:
        pass  # the home screen is not running: nothing to show it in


# --- the watch --------------------------------------------------------------------------------
def watch():
    """Hear the network and Bluetooth change, check after things settle, tell what is new.
    While the watch is switched off it only listens to desktop.json for the switch."""
    import threading

    gi = __import__("gi")
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib

    loop = GLib.MainLoop()
    st: dict = {"procs": [], "subs": [], "timer": 0, "busy": False, "again": False, "last": 0.0}

    def checked(rep, facts):
        st["busy"] = False
        new = to_tell(rep, load(KNOWN, {}))
        if new:
            if switches()[1]:
                threading.Thread(
                    target=lambda: (with_ai(rep, facts), GLib.idle_add(told_now, rep, new)), daemon=True
                ).start()
            else:
                told_now(rep, new)
        if st["again"]:
            st["again"] = False
            soon(10)
        return False

    def told_now(rep, new):
        threading.Thread(target=tell, args=(rep, new), daemon=True).start()
        return False

    def go():
        st["timer"] = 0
        if st["busy"]:
            st["again"] = True
            return False
        st["busy"], st["last"] = True, time.time()

        def work():
            try:
                rep, facts = check()
            except Exception:
                report()
                st["busy"] = False
                return
            GLib.idle_add(checked, rep, facts)

        threading.Thread(target=work, daemon=True).start()
        return False

    def soon(seconds=6):
        if st["timer"]:
            GLib.source_remove(st["timer"])
        st["timer"] = GLib.timeout_add_seconds(seconds, go)

    def soon_on_neigh(line):
        # The neighbour table changes all the time; only the router answering with a new address counts.
        m = re.match(r"(\S+) dev \S+ lladdr (\S+)", line)
        if not m or m.group(1) != st.get("gw"):
            if m and not st.get("gw"):
                st["gw"] = default_route().get("gateway")
            return
        mac = m.group(2).upper()
        if st.get("gwmac") and mac != st["gwmac"]:
            soon(3)
        st["gwmac"] = mac

    def listen_neigh():
        try:
            p = subprocess.Popen(
                ["ip", "-4", "monitor", "neigh"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
            )
        except OSError:
            report()
            return
        st["procs"].append(p)

        def readable(src, _cond):
            line = src.readline()
            if not line:
                return False
            soon_on_neigh(line)
            return True

        GLib.io_add_watch(p.stdout, GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP, readable)

    def on_nm(_c, _s, _path, _iface, member, params):
        if member == "StateChanged" or "PrimaryConnection" in (
            params.unpack()[1] if member == "PropertiesChanged" else {}
        ):
            st["gw"], st["gwmac"] = None, None
            soon(8)  # a new network: look once it has an address

    def on_bluez(_c, _s, _path, _iface, _member, params):
        iface, changed, _ = params.unpack()
        if iface in ("org.bluez.Adapter1", "org.bluez.Device1") and {"Discoverable", "Pairable", "Paired"} & set(
            changed
        ):
            soon(3)

    def start():
        if st["procs"] or st["subs"]:
            return
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
            st["bus"] = bus
            st["subs"] = [
                bus.signal_subscribe("org.freedesktop.NetworkManager", "org.freedesktop.NetworkManager", "StateChanged",
                                     "/org/freedesktop/NetworkManager", None, Gio.DBusSignalFlags.NONE, on_nm),
                bus.signal_subscribe("org.freedesktop.NetworkManager", "org.freedesktop.DBus.Properties",
                                     "PropertiesChanged", "/org/freedesktop/NetworkManager", None,
                                     Gio.DBusSignalFlags.NONE, on_nm),
                bus.signal_subscribe("org.bluez", "org.freedesktop.DBus.Properties", "PropertiesChanged", None, None,
                                     Gio.DBusSignalFlags.NONE, on_bluez),
            ]  # fmt: skip
        except Exception:
            report()
        listen_neigh()
        soon(2)

    def stop():
        for p in st["procs"]:
            p.terminate()
        for sub in st["subs"]:
            st["bus"].signal_unsubscribe(sub)
        st["procs"], st["subs"] = [], []

    def apply(*_):
        on = switches()[0]
        if on:
            start()
        else:
            stop()

    DESKTOP.parent.mkdir(parents=True, exist_ok=True)
    mon = Gio.File.new_for_path(str(DESKTOP.parent)).monitor_directory(Gio.FileMonitorFlags.NONE, None)
    mon.connect("changed", lambda _m, f, _o, _e: f.get_basename() == DESKTOP.name and apply())
    apply()
    try:
        loop.run()
    finally:
        stop()


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "watch":
        watch()
    elif cmd == "check":
        rep, _ = check()
        print(json.dumps(rep, indent=1, ensure_ascii=False))
    elif cmd == "ai":
        rep, facts = check()
        if switches()[1]:
            rep = with_ai(rep, facts)
        print(json.dumps(rep, indent=1, ensure_ascii=False))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
