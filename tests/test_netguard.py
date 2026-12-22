"""kuhaku-netguard.py: the network watch's rules, from what it saw to what it says."""

import unittest

from tests.util import load_file

ng = load_file("kuhaku-netguard.py")

GW_MAC = "AA:BB:CC:00:00:01"


def ap(ssid, bssid, sec="WPA2", on=False):
    return {"on": on, "ssid": ssid, "bssid": bssid, "sec": sec, "signal": "70"}


def facts(**kw):
    f = {
        "at": 0,
        "dev": "wlan0",
        "gw": "192.168.1.1",
        "kind": "wifi",
        "conn": "Home",
        "dns": ["192.168.1.1"],
        "vpn_route": False,
        "vpn_nm": [],
        "vpn_ifaces": [],
        "aps": [ap("Home", "1C:11:22:00:00:01", "WPA2 WPA3", on=True)],
        "open_saved": [],
        "neigh": [{"ip": "192.168.1.1", "mac": GW_MAC, "state": "REACHABLE"}],
        "router_doors": [],
        "tls": "ok",
        "firewall": True,
        "listening": [],
        "bt": {"present": True, "on": True, "visible": False, "pairable": False, "paired": {}},
    }
    f.update(kw)
    return f


def ids(findings, level=None):
    return {x["id"] for x in findings if level is None or x["level"] == level}


class Rules(unittest.TestCase):
    def test_a_quiet_home_network_is_all_ok(self):
        found, _ = ng.assess(facts(), {}, now=1000)
        self.assertEqual(ng.level_of(found), "ok")

    def test_an_open_network_without_vpn_is_worth_a_look(self):
        f = facts(aps=[ap("Cafe", "00:11:22:33:44:55", "", on=True)], firewall=False)
        found, _ = ng.assess(f, {}, now=1000)
        self.assertIn("wifi-open", ids(found, "warn"))
        self.assertIn("firewall-off", ids(found, "warn"))
        f["vpn_nm"] = ["Work VPN"]
        found, _ = ng.assess(f, {}, now=1000)
        self.assertIn("wifi-open", ids(found, "note"))

    def test_an_open_copy_of_the_network_is_an_alert(self):
        f = facts(aps=[ap("Home", "1C:11:22:00:00:01", "WPA2", on=True), ap("Home", "66:77:88:99:AA:BB", "")])
        found, _ = ng.assess(f, {}, now=1000)
        self.assertIn("wifi-twin-open", ids(found, "alert"))

    def test_one_access_point_from_another_maker_is_noted_not_alarmed(self):
        aps = [ap("Office", f"1C:11:22:33:44:{i:02X}", on=i == 0) for i in range(4)] + [
            ap("Office", "92:AB:CD:12:34:56")
        ]
        found, _ = ng.assess(facts(aps=aps), {}, now=1000)
        self.assertIn("wifi-odd-ap", ids(found, "note"))
        aps = [ap("Office", f"1C:11:22:33:44:{i:02X}") for i in range(4)] + [ap("Office", "92:AB:CD:12:34:56", on=True)]
        found, _ = ng.assess(facts(aps=aps), {}, now=1000)
        self.assertIn("wifi-odd-ap", ids(found, "warn"))

    def test_a_mesh_of_one_maker_is_fine(self):
        aps = [ap("Office", f"{b}:11:22:33:44:{i:02X}", on=i == 0) for i in range(3) for b in ("1C", "22")]
        found, _ = ng.assess(facts(aps=aps), {}, now=1000)
        self.assertNotIn("wifi-odd-ap", ids(found))

    def test_a_weaker_lock_than_before_is_an_alert(self):
        _, known = ng.assess(facts(), {}, now=1000)
        f = facts(aps=[ap("Home", "1C:11:22:00:00:01", "WPA1", on=True)])
        found, _ = ng.assess(f, known, now=2000)
        self.assertIn("wifi-downgrade", ids(found, "alert"))

    def test_a_new_router_is_told_for_a_day(self):
        _, known = ng.assess(facts(), {}, now=1000)
        moved = facts(neigh=[{"ip": "192.168.1.1", "mac": "DE:AD:BE:EF:00:01", "state": "REACHABLE"}])
        found, known = ng.assess(moved, known, now=2000)
        self.assertIn("router-changed", ids(found, "warn"))
        found, _ = ng.assess(moved, known, now=2000 + ng.FRESH + 1)
        self.assertNotIn("router-changed", ids(found))

    def test_another_device_with_the_routers_address_is_an_alert(self):
        neigh = [{"ip": "192.168.1.1", "mac": GW_MAC, "state": "REACHABLE"},
                 {"ip": "192.168.1.66", "mac": GW_MAC, "state": "REACHABLE"}]  # fmt: skip
        found, _ = ng.assess(facts(neigh=neigh), {}, now=1000)
        self.assertIn("arp-twin", ids(found, "alert"))

    def test_a_failing_secure_handshake_is_an_alert(self):
        found, _ = ng.assess(facts(tls="bad: self-signed certificate"), {}, now=1000)
        self.assertIn("tls-bad", ids(found, "alert"))
        self.assertEqual(found[0]["id"], "tls-bad")  # worst first

    def test_plain_text_router_doors_are_worth_a_look(self):
        found, _ = ng.assess(facts(router_doors=[23, 8291]), {}, now=1000)
        self.assertIn("router-plain", ids(found, "warn"))
        self.assertIn("router-admin", ids(found, "note"))

    def test_bluetooth_visible_and_new_pairings(self):
        bt = {"present": True, "on": True, "visible": True, "pairable": True, "paired": {"11:22:33:44:55:66": "Phone"}}
        found, known = ng.assess(facts(bt=bt), {}, now=1000)
        self.assertIn("bt-visible", ids(found, "warn"))
        self.assertFalse(any(i.startswith("bt-new") for i in ids(found)))  # the first look learns, it does not accuse
        bt = {**bt, "paired": {**bt["paired"], "AA:AA:AA:AA:AA:AA": "Unknown"}}
        found, known = ng.assess(facts(bt=bt), known, now=2000)
        self.assertIn("bt-new-AA:AA:AA:AA:AA:AA", ids(found, "warn"))
        found, _ = ng.assess(facts(bt=bt), known, now=2000 + ng.FRESH + 1)
        self.assertNotIn("bt-new-AA:AA:AA:AA:AA:AA", ids(found))

    def test_saved_open_networks_are_noted(self):
        found, _ = ng.assess(facts(open_saved=["Airport Free"]), {}, now=1000)
        self.assertIn("saved-open", ids(found, "note"))


class Telling(unittest.TestCase):
    def test_told_once_a_day(self):
        found, _ = ng.assess(facts(tls="bad: x", firewall=False), {}, now=1000)
        rep = {"findings": found}
        self.assertEqual({x["id"] for x in ng.to_tell(rep, {}, now=1000)}, {"tls-bad"})  # notes never make a card
        told = {"told": {"tls-bad|" + found[0]["title"]: 1000}}
        self.assertEqual(ng.to_tell(rep, told, now=2000), [])
        self.assertEqual(len(ng.to_tell(rep, told, now=1000 + ng.TELL_AGAIN)), 1)

    def test_the_ai_never_sees_whole_hardware_addresses(self):
        text = ng.masked({"neigh": [{"mac": "AA:BB:CC:DD:EE:FF"}], "aps": [{"bssid": "1C:11:22:33:44:4E"}]})
        self.assertNotIn("DD:EE:FF", text)
        self.assertIn("AA:BB:CC:xx:xx:xx", text)
        self.assertIn("1C:11:22:xx:xx:xx", text)

    def test_switches_default_on(self):
        self.assertEqual(ng.switches(), (True, True))


if __name__ == "__main__":
    unittest.main()
