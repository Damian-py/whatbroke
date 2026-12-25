"""python tests.py - checks that work on any system, using made-up data for all three."""
import copy, json, os, random, sys, tempfile, time, unittest
sys.dont_write_bytecode = True
import whatbroke as w
NOW = time.time()
H = w.HOUR

NOISE = {"linux": ["firefox", "libssl3t64", "python3-apt", "gimp", "libreoffice-core", "fonts-noto", "linux-headers-generic", "curl", "vim", "libnetfilter-conntrack3", "network-manager-l10n", "sound-theme-freedesktop", "libasound2-doc", "cups", "bash"],
         "windows": ["Mozilla Firefox", "Steam", "7-Zip", "Zoom", "Microsoft Edge", "VLC media player", "Python 3.13", "Discord"],
         "mac": ["Firefox", "Zoom", "Slack", "Spotify", "Xcode", "Discord", "Pages", "Numbers"]}
# os, topic, section, key, old, new, extra state when broken
CASES = [
 ("linux", "wifi", "kernel", "running kernel", "7.0.0-55-generic", "7.0.0-56-generic", {}),
 ("linux", "wifi", "package", "linux-firmware", "20260801", "20261201", {}),
 ("linux", "wifi", "package", "network-manager", "1.52", "1.54", {}),
 ("linux", "wifi", "config", "/etc/modprobe.d/blacklist.conf", "aa", "bb", {}),
 ("linux", "wifi", "driver", "network device 8086:095a", "iwlwifi", "NO DRIVER", {"wifi_adapter": "no"}),
 ("linux", "wifi", "service", "wpa_supplicant.service", "enabled, active", "masked", {}),
 ("linux", "sound", "package", "pipewire", "1.4", "1.6", {}),
 ("linux", "sound", "user service", "wireplumber.service", "enabled", "enabled, failed", {}),
 ("linux", "sound", "config", "/etc/pulse/default.pa", "aa", "bb", {}),
 ("windows", "wifi", "driver", "NET: Intel(R) Wi-Fi 6 AX201 160MHz", "23.40", "23.90", {}),
 ("windows", "wifi", "update", "KB5099999", None, "Security Update", {}),
 ("windows", "wifi", "service", "WlanSvc", "Auto, Running", "Disabled, Stopped", {}),
 ("windows", "wifi", "package", "NordVPN", None, "8.1", {}),
 ("windows", "sound", "driver", "MEDIA: Realtek(R) Audio", "6.0.1", "6.0.9", {}),
 ("windows", "sound", "service", "Audiosrv", "Auto, Running", "Auto, Stopped", {}),
 ("mac", "wifi", "system", "macOS", "26.1 (25B1)", "26.2 (25C1)", {}),
 ("mac", "wifi", "system extension", "com.example.vpn.tunnel", None, "2.0/2.0", {}),
 ("mac", "sound", "driver", "com.rogueamoeba.audio-driver", None, "11.8", {}),
]

def world(osname, topic, sec, key, old, new, extra, seed):
    """Ten snapshots, noise at every step, one guilty change at step six."""
    r = random.Random(seed); base = {
        "package": {("%s%s" % (n, i or "")): "1.0" for n in NOISE[osname] for i in range(14)},
        "service": {"svc%d" % i: "enabled" for i in range(40)}, "driver": {"HIDCLASS: mouse %d" % i if osname == "windows" else "graphics device %d" % i: "1" for i in range(8)},
        "config": {"/etc/systemd/system/thing%d.conf" % i: "x" for i in range(8)}, "log": {"old error %d" % i: 1 for i in range(20)}, "module": {},
        "system" if osname != "linux" else "kernel": {}, "update": {}, "startup": {},
        "state": dict(wifi_adapter="yes", wifi_radio="on", wifi_link="up", internet_route="yes", sound_device="yes", sound_muted="no", sound_volume=50, disk_used_percent=60)}
    base.setdefault(sec, {})
    if old is not None: base[sec][key] = old
    out, cur = [], base
    for i in range(10):
        cur = copy.deepcopy(cur)
        for n in r.sample(sorted(cur["package"]), 25):
            if (sec, n) != ("package", key): cur["package"][n] = "1.%d" % r.randrange(1, 10 ** 6)
        for n in r.sample(sorted(cur["config"]), 1):
            if n != key: cur["config"][n] = str(r.random())
        cur["log"]["random new error %d" % i] = 1
        cur["config"]["/etc/resolv.conf"] = str(i)          # changes every time: must not win
        if i == 8 and osname == "linux": cur["package"]["wireless-regdb"] = "late"   # tempting, but after the break
        if i >= 6:
            cur[sec].pop(key, None)
            if new is not None: cur[sec][key] = new
            cur["state"].update({"wifi_link": "down", "internet_route": "no"} if topic == "wifi" else {"sound_device": "no"}); cur["state"].update(extra)
        out.append({"version": 1, "os": osname, "time": NOW - (9 - i) * 6 * H, "good": False, "sections": cur, "failed": {}})
    return out

def suspects(topic, snaps, since=None):
    base, _ = w.pick_base(topic, snaps[:-1], snaps[-1], since)
    ch, _ = w.compare(base, snaps[-1])
    return base, w.rank(topic, ch, snaps, base, snaps[-1])[0], ch

class Culprits(unittest.TestCase):
    def test_guilty_change_is_found(self):
        for case in CASES:
            for seed in range(5):
                snaps = world(*case, seed); base, sus, ch = suspects(case[1], snaps)
                top = [(c.section, c.key) for c in sus[:3]]
                with self.subTest(case=case[:4], seed=seed, top=top, changes=len(ch)):
                    self.assertEqual(base["time"], snaps[5]["time"]); self.assertGreater(len(ch), 60)
                    self.assertEqual(top[0], case[2:4])
    def test_when_you_must_say_since(self):
        """Tool cannot see the fault itself, user gives the date: guilty one must still be in the top 3."""
        for case in CASES:
            for seed in range(5):
                snaps = world(*case, seed)
                for s in snaps[6:]: s["sections"]["state"] = dict(snaps[0]["sections"]["state"])
                _, sus, ch = suspects(case[1], snaps, NOW - 50 * H)
                with self.subTest(case=case[:4], seed=seed, top=[(c.section, c.key) for c in sus[:4]]):
                    self.assertIn(case[2:4], [(c.section, c.key) for c in sus[:3]])
    def test_nothing_guilty_means_no_strong_claim(self):
        for o in NOISE:
            snaps = world(o, "wifi", "package", "zzz", "1", "1", {}, 3)
            for s in snaps: s["sections"]["config"].pop("/etc/resolv.conf"); s["sections"]["package"].pop("wireless-regdb", None)
            old, w.OS = w.OS, o
            try: self.assertNotIn("most likely", w.report("wifi", snaps[:-1], snaps[-1]).replace("(most likely first)", ""))
            finally: w.OS = old

class Logic(unittest.TestCase):
    def setUp(self): self.snaps = world(*CASES[0], 1)
    def test_reports_never_crash(self):
        real = w.OS
        try:
            for case in CASES:
                w.OS = case[0]; snaps = world(*case, 0)
                for topic in w.TOPICS:
                    for n in (0, 1, 9): self.assertTrue(w.report(topic, snaps[:n], snaps[-1]))
                self.assertTrue(w.report("wifi", [], {**snaps[-1], "sections": {}}))
        finally: w.OS = real
    def test_failed_section_is_not_mass_removal(self):
        a, b = self.snaps[0], copy.deepcopy(self.snaps[0]); del b["sections"]["package"]
        ch, blind = w.compare(a, b); self.assertEqual((ch, blind), ([], ["package"]))
    def test_direct_problems(self):
        def msg(topic, st, sv=None): return " ".join(m for m, _, _ in w.right_now(topic, {"sections": {"state": st, "service": sv or {}}}))
        self.assertIn("hardware switch", msg("wifi", {"wifi_radio": "off by hardware switch"})); self.assertIn("muted", msg("sound", {"sound_muted": "yes"}))
        self.assertIn("0%", msg("sound", {"sound_volume": 0})); self.assertIn("full", msg("boot", {"disk_used_percent": 99}))
        self.assertIn("WlanSvc".lower(), msg("wifi", {}, {"WlanSvc": "Auto, Stopped"})); self.assertEqual("", msg("wifi", {"wifi_radio": "on"}, {"WlanSvc": "Auto, Running"}))
    def test_slow_boot(self):
        a, b = copy.deepcopy(self.snaps[0]), copy.deepcopy(self.snaps[0]); a["time"] -= 9 * H
        a["sections"]["state"]["boot_seconds"], b["sections"]["state"]["boot_seconds"] = 14.0, 48.0
        a["sections"]["boot time"], b["sections"]["boot time"] = {"snapd.service": 1.0}, {"snapd.service": 31.0}
        b["sections"]["service"]["badthing.service"] = "enabled"; t = w.report("boot", [a], b)
        self.assertIn("faster then", t); self.assertIn("snapd.service", t); self.assertIn("badthing", t)
    def test_since(self):
        t = time.mktime((2026, 12, 24, 15, 0, 0, 0, 0, -1)); f = lambda x: time.strftime("%Y-%m-%d %H", time.localtime(w.parse_since(x, t)))
        self.assertEqual([f(x) for x in ("3d", "12h", "yesterday", "monday", "thursday", "2026-12-01")], ["2026-12-21 15", "2026-12-24 03", "2026-12-23 00", "2026-12-21 00", "2026-12-17 00", "2026-12-01 00"])
        for bad in ("soon", "money", "3x", ""): self.assertRaises(SystemExit, w.parse_since, bad)
    def test_short_command(self):
        import contextlib, io
        from unittest import mock
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"WHATBROKE_HOME": d}), mock.patch.object(w, "take", lambda: copy.deepcopy(self.snaps[-1])), contextlib.redirect_stderr(io.StringIO()):
            for args in (["wifi"], ["why", "wifi"], ["any", "--since", "3d"]):
                with contextlib.redirect_stdout(io.StringIO()) as o: self.assertEqual(w.main(args), 0)
                self.assertTrue(o.getvalue().strip())
    def test_storage(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["WHATBROKE_HOME"] = d
            try:
                for days in list(range(0, 13)) + list(range(20, 400, 2)): w.write({"version": 1, "os": w.OS, "time": NOW - days * w.DAY, "good": days == 398, "sections": {}, "failed": {}})
                (w.home() / "20200101-000000.json.gz").write_bytes(b"junk"); err, sys.stderr = sys.stderr, open(os.devnull, "w")
                try: self.assertEqual(len(w.load_all()), 13 + 190); w.prune(NOW); left = w.load_all()
                finally: sys.stderr.close(); sys.stderr = err
                self.assertTrue(13 + 22 <= len(left) <= 13 + 28, len(left)); self.assertTrue(left[0]["good"])
            finally: del os.environ["WHATBROKE_HOME"]

class Parsers(unittest.TestCase):
    def test_linux(self):
        self.assertEqual(w.parse_boot("Startup finished in 5.776s (firmware) + 9.719s (loader) + 3.435s (kernel) + 1min 2.652s (userspace) = 1min 31.583s \ngraphical.target reached after 11.827s in userspace."), 66.1)
        u = w.parse_units("a.service enabled enabled\nb.service masked enabled\ngetty@.service enabled enabled\n", "a.service loaded failed failed A\n  NetworkManager.service loaded active running N\nb.service masked inactive dead b\n")
        self.assertEqual(u, {"a.service": "enabled, failed", "b.service": "masked", "NetworkManager.service": "loaded, active"})
        self.assertEqual(w.calm("iwlwifi 0000:03:00.0: error 0xDEAD 17"), w.calm("iwlwifi 0000:04:00.0: error 0xbeef 99"))
    def test_mac(self):
        self.assertEqual(w.parse_ports("\nHardware Port: Ethernet\nDevice: en1\nEthernet Address: a\n\nHardware Port: Wi-Fi\nDevice: en0\nEthernet Address: b\n"), {"Ethernet": "en1", "Wi-Fi": "en0"})
        self.assertEqual(w.parse_volume("output volume:50, input volume:75, alert volume:100, output muted:false"), (50, "no"))
        self.assertEqual(w.parse_volume("output volume:missing value, input volume:75, alert volume:100, output muted:missing value"), (None, None))
        self.assertEqual(w.parse_bundles("  195  0 0xffffff7f 0x1000 0x1000 com.apple.iokit.X (1.0) 11-22 <1>\n 196 0 0xffffff7f 0x1000 0x1000 com.foo.driver.Bar (2.1.0) AA-BB <3>\n*\t*\tTEAM123\tat.obdev.littlesnitch.networkextension (6.1/6100)\tLittle Snitch\t[activated enabled]"),
                         {"com.foo.driver.Bar": "2.1.0", "at.obdev.littlesnitch.networkextension": "6.1/6100"})
        self.assertEqual(w.parse_history("Display Name          Version    Date\n------------          -------    ----\nmacOS 26.2            26.2       12/20/2026, 10:11:12\n"), {"macOS 26.2": "26.2"})
    def test_windows(self):
        s = w.Snap(); w.merge_windows(s, '\ufeff{"sections":{"service":{"CDPUserSvc_4f3a1":"Auto/Running","Foo":"Manual/Running","WlanSvc":"Auto/Stopped"},"state":{"wifi_link":"up"}},"failed":{"log":"no"}}')
        self.assertEqual(s.sections["service"], {"CDPUserSvc": "Auto, Running", "Foo": "Manual", "WlanSvc": "Auto, Stopped"}); self.assertEqual(s.failed, {"log": "no"})

class Schedule(unittest.TestCase):
    """Writes the timer files into a temp home. Nothing is really switched on."""
    def test_all_three(self):
        from pathlib import Path
        from unittest import mock
        real, calls = w.OS, []
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": d}), mock.patch.object(Path, "home", lambda: Path(d)), \
             mock.patch.object(w, "run", lambda c, *a: calls.append(c) or ""), mock.patch.object(w, "me", lambda: ["/my py/python3", "/a b/50% $x/whatbroke.py"]), \
             mock.patch.object(os, "getuid", lambda: 501, create=True), mock.patch("builtins.print"):
            try:
                w.OS = "linux"; w.schedule("on"); u = Path(d) / "systemd" / "user" / "whatbroke.service"
                self.assertIn('ExecStart="/my py/python3" "/a b/50%% $$x/whatbroke.py" "snap" "--quiet"', u.read_text()); w.schedule("off"); self.assertFalse(u.exists())
                w.OS = "mac"; w.schedule("on"); f = Path(d) / "Library" / "LaunchAgents" / "local.whatbroke.plist"
                import plistlib; self.assertEqual(plistlib.loads(f.read_bytes())["ProgramArguments"][1:], ["/a b/50% $x/whatbroke.py", "snap", "--quiet"]); w.schedule("off"); self.assertFalse(f.exists())
                w.OS = "windows"; w.schedule("on"); c = next(c for c in calls if "/Create" in c); self.assertTrue(c[-1].endswith('"/a b/50% $x/whatbroke.py" snap --quiet')); w.schedule("off")
            finally: w.OS = real

class WindowsWakingUp(unittest.TestCase):
    def test_service_that_starts_is_no_change_but_one_that_stops_is(self):
        snap = lambda v: {"sections": {"service": {"DPS": v}}}
        self.assertEqual(w.compare(snap("Auto, Stopped"), snap("Auto, Running"))[0], [])
        self.assertEqual(len(w.compare(snap("Auto, Running"), snap("Auto, Stopped"))[0]), 1)

class NoWifiCard(unittest.TestCase):
    def test_wifi_service_only_matters_with_a_card_or_when_asked(self):
        ask = lambda topic, card: len(w.right_now(topic, {"sections": {"state": {"wifi_adapter": card}, "service": {"WlanSvc": "Auto, Stopped"}}}))
        self.assertEqual((ask("any", "no"), ask("any", "yes")), (0, 1)); self.assertGreaterEqual(ask("wifi", "no"), 1)

class AfterARestart(unittest.TestCase):
    """The classic case: you change something on Monday, it does nothing, you restart on
    Thursday and wifi is dead. The guilty change sits BEFORE the last snapshot where wifi
    still worked, so a plain last-good comparison cannot see it at all."""
    def build(self, guilty_step=3, boot_id=True, osname="linux"):
        snaps = world(osname, "wifi", "package", "unused-key", None, None, {}, 7)
        for i, s in enumerate(snaps):
            sec = s["sections"]
            sec["module"]["iwlwifi"] = "in use"
            if boot_id: sec["state"]["boot_id"] = "run-A" if i < 6 else "run-B"
            sec["state"].update(wifi_adapter="yes", wifi_radio="on", wifi_link="up", internet_route="yes")
            if i >= guilty_step: sec["config"]["/etc/modprobe.d/blacklist.conf"] = "blacklist iwlwifi"
            if i >= 6:                                   # the restart: now the blacklist bites
                sec["module"].pop("iwlwifi", None)
                sec["state"].update(wifi_adapter="no", wifi_link="down", internet_route="no")
                sec["package"]["network-manager"] = "1.54"      # innocent, lands at the same moment
        return snaps
    def test_guilty_change_before_the_restart_is_found(self):
        snaps = self.build()
        base, reason = w.pick_base("wifi", snaps[:-1], snaps[-1])
        self.assertLess(base["time"], snaps[5]["time"], "window was not widened past the restart")
        self.assertIn("restarted", reason)
        _, sus, _ = suspects("wifi", snaps)
        self.assertEqual((sus[0].section, sus[0].key), ("config", "/etc/modprobe.d/blacklist.conf"))
        self.assertIn("restart", " ".join(sus[0].why))
    def test_innocent_change_at_the_restart_does_not_win(self):
        sus = suspects("wifi", self.build())[1]
        top = [(c.section, c.key) for c in sus]
        self.assertLess(top.index(("package", "network-manager")), 99)
        self.assertGreater(top.index(("package", "network-manager")), 0, "innocent package must not be first")
    def test_without_a_boot_id_nothing_changes(self):
        """Old snapshots and systems where boot_id could not be read must behave as before."""
        snaps = self.build(boot_id=False)
        base, reason = w.pick_base("wifi", snaps[:-1], snaps[-1])
        self.assertEqual(base["time"], snaps[5]["time"]); self.assertNotIn("restarted", reason)
    def test_no_restart_means_no_boost(self):
        """Same guilty file, but no restart: it must not get the restart reason."""
        snaps = self.build(guilty_step=6)
        for s in snaps: s["sections"]["state"]["boot_id"] = "run-A"
        sus = suspects("wifi", snaps)[1]
        self.assertNotIn("restart", " ".join(w for c in sus for w in c.why))

class DamagedSnapshot(unittest.TestCase):
    """A hand-edited or half-written snapshot must never crash the tool."""
    def test_junk_values_do_not_crash(self):
        snaps = world(*CASES[0], 2)
        bad = {"disk_used_percent": "not a number", "sound_volume": None, "boot_seconds": "slow",
               "wifi_link": ["up"], "sound_muted": {"x": 1}}
        snaps[-1]["sections"]["state"].update(bad)
        snaps[-1]["sections"]["package"]["weird \u2603 name"] = "\u2764" * 50
        snaps[-1]["sections"]["config"]["/etc/" + "y" * 400] = "z"
        real = w.OS
        try:
            w.OS = "linux"
            for topic in w.TOPICS: self.assertTrue(w.report(topic, snaps[:-1], snaps[-1]))
        finally: w.OS = real
    def test_section_that_is_not_a_dict_is_blind_not_a_crash(self):
        a, b = copy.deepcopy(self.snaps[0]), copy.deepcopy(self.snaps[0])
        b["sections"]["package"] = "broken"
        ch, blind = w.compare(a, b); self.assertEqual((ch, blind), ([], ["package"]))
    def setUp(self): self.snaps = world(*CASES[0], 1)
    def test_num(self):
        self.assertEqual([w.num(x) for x in (5, "5", 5.5, "5.5", None, "x", [1], True)],
                         [5.0, 5.0, 5.5, 5.5, None, None, None, None])

class ThisComputer(unittest.TestCase):
    def test_real_snapshot(self):
        a, b = w.take(), w.take()
        print("\nreal snapshot on %s: %d things, could not read: %s" % (w.OS, sum(map(len, a["sections"].values())), a["failed"] or "nothing"))
        json.dumps(a); self.assertNotIn("powershell", a["failed"]); self.assertTrue(a["sections"].get("package")); self.assertTrue(a["sections"].get("state"))
        self.assertLess(len(w.compare(a, b)[0]), 5, [c.text() for c in w.compare(a, b)[0]])

if __name__ == "__main__": unittest.main()
