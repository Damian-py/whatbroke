#!/usr/bin/env python3
"""whatbroke - it worked yesterday. What changed?

  whatbroke snap            take a snapshot of this computer now
  whatbroke wifi            find what most likely broke it (also: sound, boot, any)
  whatbroke good            mark this moment as "everything works"
  whatbroke diff            show every change (add --since 3d)
  whatbroke list            show saved snapshots
  whatbroke schedule on     take a snapshot every 6 hours (off, status)
  whatbroke demo            see an example with made-up data

--since takes 3d, 12h, yesterday, monday or 2026-12-20.

Works on Windows, macOS and Linux. Needs Python 3.8+ and nothing else.
It only reads and reports. It never changes settings and never uses the internet.
Snapshots stay on this computer. Config files are stored as fingerprints, not text."""
import argparse, datetime as dt, gzip, hashlib, json, os, plistlib, re, shutil, subprocess, sys, tempfile, time
from collections import Counter, defaultdict
from pathlib import Path

VERSION = 1
OS = {"win32": "windows", "darwin": "mac"}.get(sys.platform, "linux")
HOUR, DAY = 3600, 86400
TOPICS = ("wifi", "sound", "boot", "any")

# ==================================================================== helpers
def run(cmd, timeout=25):
    """Run a read-only command. Raises if it is missing, fails or hangs."""
    kw = {"creationflags": 0x08000000} if OS == "windows" else {}
    env = dict(os.environ, LC_ALL="C", LANG="C", SYSTEMD_PAGER="", SYSTEMD_COLORS="0")
    p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, env=env, **kw)
    if p.returncode:
        raise RuntimeError("%s: exit %s %s" % (cmd[0], p.returncode, p.stderr.decode("utf-8", "replace").strip()[:200]))
    return p.stdout.decode("utf-8", "replace")

def have(cmd): return shutil.which(cmd) is not None
def read(path):
    try: return Path(path).read_text(errors="replace").strip()
    except OSError: return None

def fingerprint(paths):
    """path -> short hash. Never stores the text, since config files can hold passwords."""
    out = {}
    for p in paths:
        p = Path(p)
        try:
            if not p.is_file(): continue
            try:
                if p.stat().st_size > 5_000_000: raise PermissionError
                out[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()[:12]
            except PermissionError:
                s = p.stat(); out[str(p)] = "unreadable, %d bytes, changed %d" % (s.st_size, s.st_mtime)
        except OSError: pass
    return out

def tree(*roots):
    for r in roots:
        r = Path(r).expanduser()
        if r.is_file(): yield r
        else:
            try: yield from sorted(p for p in r.rglob("*") if p.is_file())[:400]
            except OSError: pass

def calm(line):
    """Strip numbers from a log line so that the same error always looks the same."""
    line = re.sub(r"0x[0-9a-f]+|\b[0-9a-f]{2}(:[0-9a-f]{2}){5}\b|\b[0-9a-f-]{16,}\b", "#", line, flags=re.I)
    return re.sub(r"\d+", "#", re.sub(r"\s+", " ", line)).strip()[:160]

class Snap:
    """Collects sections. A part that fails is noted, so it never looks like 'everything was removed'."""
    def __init__(self): self.sections, self.failed = {}, {}
    def add(self, name, fn):
        try: self.sections[name] = {str(k): v for k, v in fn().items() if v is not None}
        except Exception as e: self.failed[name] = ("%s: %s" % (type(e).__name__, e))[:200]
    def state(self, key, fn):
        try:
            v = fn()
            if v is not None: self.sections.setdefault("state", {})[key] = v
        except Exception as e: self.failed["state." + key] = ("%s: %s" % (type(e).__name__, e))[:200]

yn = lambda v: "yes" if v else "no"

# ==================================================================== Linux
KEY_UNITS = ("NetworkManager", "wpa_supplicant", "iwd", "systemd-resolved", "systemd-networkd", "bluetooth", "connman")

def parse_units(files, units):
    """systemctl list-unit-files + list-units -> name: 'enabled', 'enabled, failed', 'enabled, active'"""
    out = {}
    for l in files.splitlines():
        p = l.split()
        if len(p) >= 2 and "@" not in p[0]: out[p[0]] = p[1]
    for l in units.splitlines():
        p = l.lstrip("*\u25cf ").split()
        if len(p) < 4: continue
        if p[2] == "failed" or p[0].rsplit(".", 1)[0] in KEY_UNITS: out[p[0]] = "%s, %s" % (out.get(p[0], "loaded"), p[2])
    return out

def parse_seconds(text):
    """'1min 2.5s' / '830ms' -> seconds"""
    m = re.findall(r"([\d.]+)(h|min|ms|us|s)\b", text)
    return round(sum(float(n) * {"h": 3600, "min": 60, "s": 1, "ms": .001, "us": 1e-6}[u] for n, u in m), 2) if m else None

def collect_linux(s):
    def packages():
        out = {}
        if have("dpkg-query"):
            for l in run(["dpkg-query", "-W", "-f", "${db:Status-Abbrev}\t${Package}\t${Architecture}\t${Version}\n"]).splitlines():
                st, name, arch, ver = l.split("\t")
                if st.startswith("ii") or st.startswith("hi"): out[name if arch != "i386" else name + ":i386"] = ver
        elif have("rpm"):
            many = defaultdict(list)
            for l in run(["rpm", "-qa", "--qf", "%{NAME}\t%{VERSION}-%{RELEASE}\n"]).splitlines():
                n, v = l.split("\t"); many[n].append(v)
            out = {n: ", ".join(sorted(v)) for n, v in many.items()}
        elif have("pacman"): out = dict(l.split(None, 1) for l in run(["pacman", "-Q"]).splitlines())
        elif have("apk"):
            for l in run(["apk", "info", "-v"]).splitlines():
                m = re.match(r"(.+)-(\d[^-]*-r\d+)$", l)
                if m: out[m[1]] = m[2]
        else: raise RuntimeError("no known package manager")
        return out
    s.add("package", packages)
    if have("snap"): s.add("snap", lambda: {p[0]: p[1] + " rev " + p[2] for p in (l.split() for l in run(["snap", "list"]).splitlines()[1:]) if len(p) > 2})
    if have("flatpak"): s.add("flatpak", lambda: {p[0]: p[1] for p in (l.split("\t") for l in run(["flatpak", "list", "--columns=application,version"]).splitlines()) if len(p) > 1})
    s.add("kernel", lambda: {"running kernel": os.uname().release})
    s.add("boot option", lambda: {"kernel command line": re.sub(r"(BOOT_IMAGE|root|resume|initrd)=\S+", r"\1=...", read("/proc/cmdline") or "")})

    def drivers():
        out = {}
        for dev in Path("/sys/bus/pci/devices").iterdir():
            c = read(dev / "class") or ""
            kind = {"0x02": "network", "0x04": "sound", "0x03": "graphics", "0x01": "storage"}.get(c[:4])
            if kind:
                d = dev / "driver"
                out["%s device %s:%s" % (kind, (read(dev / "vendor") or "")[2:], (read(dev / "device") or "")[2:])] = os.path.basename(os.readlink(d)) if d.exists() else "NO DRIVER"
        return out
    s.add("driver", drivers)
    s.add("module", lambda: {l.split()[0]: "loaded" for l in read("/proc/modules").splitlines()})
    # systemctl exits non-zero in containers without systemd: then the section is just marked as not readable
    s.add("service", lambda: parse_units(run(["systemctl", "list-unit-files", "--type=service", "--no-legend", "--no-pager"]),
                                         run(["systemctl", "list-units", "--type=service", "--all", "--no-legend", "--plain", "--no-pager"])))
    s.add("user service", lambda: parse_units(run(["systemctl", "--user", "list-unit-files", "--type=service", "--no-legend", "--no-pager"]),
                                              run(["systemctl", "--user", "list-units", "--type=service", "--all", "--no-legend", "--plain", "--no-pager"])))
    s.add("config", lambda: fingerprint(tree("/etc/modprobe.d", "/etc/modules-load.d", "/etc/modules", "/etc/NetworkManager", "/etc/netplan", "/etc/wpa_supplicant",
        "/etc/iwd", "/etc/default/grub", "/etc/default/grub.d", "/etc/fstab", "/etc/crypttab", "/etc/hosts", "/etc/nsswitch.conf", "/etc/resolv.conf", "/etc/systemd/system.conf",
        "/etc/systemd/resolved.conf", "/etc/systemd/system", "/etc/udev/rules.d", "/etc/sysctl.conf", "/etc/sysctl.d", "/etc/pulse", "/etc/pipewire", "/etc/wireplumber", "/etc/asound.conf",
        "/etc/ufw", "/etc/nftables.conf", "~/.asoundrc", "~/.config/pulse/client.conf", "~/.config/pulse/default.pa", "~/.config/pulse/daemon.conf", "~/.config/pipewire", "~/.config/wireplumber")))
    s.add("startup", lambda: fingerprint(tree("/etc/xdg/autostart", "~/.config/autostart")))
    s.add("boot time", lambda: {p[1]: p[0] for p in ((parse_seconds(l), l.split()[-1]) for l in run(["systemd-analyze", "blame", "--no-pager"]).splitlines()[:40] if l.strip()) if p[0]})
    s.add("log", lambda: dict(Counter(calm(l) for l in run(["journalctl", "-b", "-p", "3", "-o", "cat", "--no-pager", "-n", "3000"]).splitlines() if l.strip()).most_common(300)))

    nets = Path("/sys/class/net")
    wifi = sorted(p for p in nets.iterdir() if (p / "wireless").exists() or (p / "phy80211").exists()) if nets.exists() else []
    s.state("wifi_adapter", lambda: yn(wifi))
    if wifi:
        s.state("wifi_link", lambda: "up" if any(read(p / "operstate") == "up" for p in wifi) else "down")
        s.state("wifi_driver", lambda: os.path.basename(os.readlink(wifi[0] / "device" / "driver")))
    def radio():
        r = [(read(p / "soft"), read(p / "hard")) for p in Path("/sys/class/rfkill").iterdir() if read(p / "type") == "wlan"]
        if not r: return None
        return "off by hardware switch" if any(h == "1" for _, h in r) else "off by software" if any(x == "1" for x, _ in r) else "on"
    s.state("wifi_radio", radio)
    s.state("internet_route", lambda: yn(any(l.split()[1] == "00000000" and l.split()[7] == "00000000" for l in read("/proc/net/route").splitlines()[1:])))
    s.state("sound_device", lambda: yn(re.search(r"^\s*\d+ \[", read("/proc/asound/cards") or "", re.M)))
    if have("pactl"):
        s.state("sound_output", lambda: run(["pactl", "get-default-sink"], 8).strip() or "none")
        s.state("sound_muted", lambda: yn("yes" in run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"], 8)))
        s.state("sound_volume", lambda: max(int(x) for x in re.findall(r"(\d+)%", run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"], 8))))
    s.state("boot_seconds", lambda: parse_boot(run(["systemd-analyze", "time"])))
    s.state("boot_id", lambda: read("/proc/sys/kernel/random/boot_id"))

def parse_boot(text):
    """Kernel + userspace only. Firmware and boot menu time depend on you, not the system."""
    parts = re.findall(r"((?:[\d.]+(?:h|min|ms|s) ?)+)\((kernel|initrd|userspace)\)", text)
    return round(sum(parse_seconds(p) or 0 for p, _ in parts), 1) if parts else None

# ==================================================================== macOS
BUNDLE = re.compile(r"\b([A-Za-z][\w-]*(?:\.[\w-]+)+) \(([^)]+)\)")
def parse_bundles(text): return {n: v for n, v in BUNDLE.findall(text) if not n.startswith("com.apple.")}
def parse_ports(text):
    return {m[0].strip(): m[1].strip() for m in re.findall(r"Hardware Port: (.+)\nDevice: (.*)", text)}
def parse_volume(text):
    v, m = re.search(r"output volume:(\d+)", text), re.search(r"output muted:(true|false)", text)
    return int(v[1]) if v else None, yn(m[1] == "true") if m else None
def parse_history(text):
    out = {}
    for l in text.splitlines():
        p = [x for x in re.split(r"\s{2,}", l.strip()) if x]
        if len(p) >= 3 and re.search(r"\d", p[-1]) and not l.startswith("-"): out[p[0]] = p[1]
        elif len(p) == 2 and re.search(r"\d+[/.-]\d+", p[1]): out[p[0]] = "installed"
    return out

def collect_mac(s):
    s.add("system", lambda: {"macOS": run(["sw_vers", "-productVersion"]).strip() + " (" + run(["sw_vers", "-buildVersion"]).strip() + ")"})
    s.add("update", lambda: parse_history(run(["softwareupdate", "--history"], 60)))
    def apps():
        out = {}
        for root in ("/Applications", "/Applications/Utilities", "~/Applications"):
            for a in Path(root).expanduser().glob("*.app"):
                try:
                    with open(a / "Contents" / "Info.plist", "rb") as f: i = plistlib.load(f)
                    out[a.stem] = str(i.get("CFBundleShortVersionString") or i.get("CFBundleVersion") or "?")
                except Exception: out[a.stem] = "?"
        return out
    s.add("package", apps)
    brew = shutil.which("brew") or next((b for b in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew") if os.path.exists(b)), None)
    if brew: s.add("brew", lambda: dict(l.split(None, 1) for l in run([brew, "list", "--versions"], 60).splitlines() if " " in l))
    s.add("driver", lambda: parse_bundles(run(["kmutil", "showloaded", "--list-only"], 40)))
    s.add("system extension", lambda: parse_bundles(run(["systemextensionsctl", "list"])))
    s.add("startup", lambda: fingerprint(tree("/Library/LaunchAgents", "/Library/LaunchDaemons", "~/Library/LaunchAgents")))
    s.add("config", lambda: fingerprint(tree("/etc/hosts", "/etc/resolver", "/etc/pf.conf", "/etc/sysctl.conf", "/Library/Preferences/SystemConfiguration/preferences.plist",
        "/Library/Preferences/SystemConfiguration/com.apple.Boot.plist", "/Library/Preferences/Audio")))
    def crashes():
        c = Counter()
        for d in ("/Library/Logs/DiagnosticReports", "~/Library/Logs/DiagnosticReports"):
            for f in Path(d).expanduser().glob("*.*"):
                if f.suffix in (".ips", ".crash", ".panic"): c["crash report: " + re.split(r"[-_]\d{4}-", f.stem)[0]] += 1
        return dict(c)
    s.add("log", crashes)

    ports = {}
    try: ports = parse_ports(run(["networksetup", "-listallhardwareports"]))
    except Exception as e: s.failed["network ports"] = str(e)[:200]
    if ports:
        s.sections["hardware"] = {"network port " + k: "present" for k in ports}
        dev = ports.get("Wi-Fi") or ports.get("AirPort")
        s.state("wifi_adapter", lambda: yn(dev))
        if dev:
            s.state("wifi_radio", lambda: "off by software" if re.search(r":\s*Off", run(["networksetup", "-getairportpower", dev])) else "on")
            s.state("wifi_link", lambda: "up" if "status: active" in run(["ifconfig", dev]) else "down")
            s.state("dns", lambda: "automatic" if "aren't any" in (t := run(["networksetup", "-getdnsservers", "Wi-Fi"])) else " ".join(t.split()))
    def route():
        try: return yn("interface:" in run(["route", "-n", "get", "default"]))
        except RuntimeError: return "no"
    s.state("internet_route", route)
    def audio():
        items = [i for g in json.loads(run(["system_profiler", "SPAudioDataType", "-json"], 60)).get("SPAudioDataType", []) for i in g.get("_items", [])]
        out = [i for i in items if i.get("coreaudio_device_output")]
        return out
    try:
        outs = audio(); s.state("sound_device", lambda: yn(outs))
        s.state("sound_output", lambda: next((i["_name"] for i in outs if i.get("coreaudio_default_audio_output_device") == "spaudio_yes"), None))
    except Exception as e: s.failed["state.sound_device"] = str(e)[:200]
    try: vol, mute = parse_volume(run(["osascript", "-e", "get volume settings"]))
    except Exception as e: vol = mute = None; s.failed["state.sound_volume"] = str(e)[:200]
    s.state("sound_volume", lambda: vol); s.state("sound_muted", lambda: mute)
    s.state("boot_id", lambda: re.search(r"sec = (\d+)", run(["sysctl", "-n", "kern.boottime"]))[1])

# ==================================================================== Windows
PS = r"""
$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch {}
$o = @{ sections = @{}; failed = @{} }
function Sec($name, $block) { $h = @{}; try { & $block $h; $o.sections[$name] = $h } catch { $o.failed[$name] = [string]$_ } }
$state = @{}
function State($key, $block) { try { $v = & $block; if ($null -ne $v) { $state[$key] = $v } } catch { $o.failed['state.' + $key] = [string]$_ } }
Sec 'system' { param($h) $r = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'; $h['Windows build'] = [string]$r.CurrentBuild + '.' + [string]$r.UBR }
Sec 'update' { param($h) Get-HotFix | ForEach-Object { if ($_.HotFixID) { $h[[string]$_.HotFixID] = [string]$_.Description } } }
Sec 'driver' { param($h) Get-CimInstance Win32_PnPSignedDriver | Where-Object { $_.DeviceName -and $_.DriverVersion } | ForEach-Object { $h[[string]$_.DeviceClass + ': ' + [string]$_.DeviceName] = [string]$_.DriverVersion } }
Sec 'device problem' { param($h) Get-PnpDevice -PresentOnly | Where-Object { [string]$_.Status -ne 'OK' } | ForEach-Object { $h[[string]$_.Class + ': ' + [string]$_.FriendlyName] = [string]$_.Problem } }
Sec 'service' { param($h) Get-CimInstance Win32_Service | ForEach-Object { $h[[string]$_.Name] = [string]$_.StartMode + '/' + [string]$_.State } }
Sec 'startup' { param($h) Get-CimInstance Win32_StartupCommand | ForEach-Object { $h[[string]$_.Name] = [string]$_.Command } }
Sec 'log' { param($h)
  try { $e = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; Level = 1, 2; StartTime = (Get-Date).AddDays(-1) } -MaxEvents 1000) }
  catch { if ($_.FullyQualifiedErrorId -match 'NoMatchingEvents') { $e = @() } else { throw } }
  $e | Group-Object { [string]$_.ProviderName + ' event ' + [string]$_.Id } | ForEach-Object { $h[[string]$_.Name] = [int]$_.Count } }
$wifi = $null
State 'wifi_adapter' { $script:wifi = @(Get-NetAdapter -Physical | Where-Object { [string]$_.PhysicalMediaType -match '802\.11' }); if ($script:wifi.Count) { 'yes' } else { 'no' } }
if ($wifi -and $wifi.Count) {
  State 'wifi_radio' { if ([string]$wifi[0].Status -eq 'Disabled') { 'off: adapter disabled' } else { 'on' } }
  State 'wifi_link' { if (@($wifi | Where-Object { [string]$_.Status -eq 'Up' }).Count) { 'up' } else { 'down' } }
  State 'wifi_driver' { [string]$wifi[0].InterfaceDescription } }
State 'internet_route' { $r = @(Get-NetRoute -ErrorAction SilentlyContinue | Where-Object { $_.DestinationPrefix -eq '0.0.0.0/0' -or $_.DestinationPrefix -eq '::/0' }); if ($r.Count) { 'yes' } else { 'no' } }
State 'sound_device' { if (@(Get-CimInstance Win32_SoundDevice | Where-Object { [string]$_.Status -eq 'OK' }).Count) { 'yes' } else { 'no' } }
State 'boot_id' { (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime().ToString('yyyyMMddHHmm') }
State 'boot_seconds' { $x = [xml](Get-WinEvent -FilterHashtable @{ LogName = 'Microsoft-Windows-Diagnostics-Performance/Operational'; Id = 100 } -MaxEvents 1).ToXml()
  [math]::Round([double](($x.Event.EventData.Data | Where-Object { $_.Name -eq 'BootTime' }).'#text') / 1000, 1) }
$o.sections['state'] = $state
$o | ConvertTo-Json -Depth 5 -Compress
"""
WIN_KEY = {"wlansvc", "audiosrv", "audioendpointbuilder", "dhcp", "dnscache", "nlasvc", "netprofm", "bthserv", "mpssvc"}

def tidy_services(d):
    """Drop the random tail of per-user services, and the running state of ones that come and go."""
    out = {}
    for k, v in d.items():
        k = re.sub(r"_[0-9a-f]{4,}$", "", k); mode, _, st = str(v).partition("/")
        out[k] = "%s, %s" % (mode, st) if k.lower() in WIN_KEY or mode == "Auto" else mode
    return out

def collect_windows(s):
    def packages():
        import winreg as w
        out = {}
        for hive, flag in ((w.HKEY_LOCAL_MACHINE, w.KEY_WOW64_64KEY), (w.HKEY_LOCAL_MACHINE, w.KEY_WOW64_32KEY), (w.HKEY_CURRENT_USER, 0)):
            try: root = w.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", 0, w.KEY_READ | flag)
            except OSError: continue
            with root:
                for i in range(w.QueryInfoKey(root)[0]):
                    try:
                        with w.OpenKey(root, w.EnumKey(root, i)) as k:
                            name = str(w.QueryValueEx(k, "DisplayName")[0]).strip()
                            try: ver = str(w.QueryValueEx(k, "DisplayVersion")[0])
                            except OSError: ver = "?"
                            if name: out[name] = ver
                    except OSError: continue
        return out
    s.add("package", packages)
    s.add("config", lambda: fingerprint([Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "drivers" / "etc" / "hosts"]))
    try: merge_windows(s, run([shutil.which("powershell") or "powershell", "-NoProfile", "-NonInteractive", "-Command", PS], 180))
    except Exception as e: s.failed["powershell"] = str(e)[:200]

def merge_windows(s, text):
    d = json.loads(text[text.index("{"):])
    for name, sec in d["sections"].items(): s.sections.setdefault(name, {}).update(sec or {})
    s.failed.update({k: str(v)[:200] for k, v in d["failed"].items()})
    if "service" in s.sections: s.sections["service"] = tidy_services(s.sections["service"])

# ==================================================================== snapshots on disk
def home():
    if os.environ.get("WHATBROKE_HOME"): return Path(os.environ["WHATBROKE_HOME"])
    if OS == "windows": return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "whatbroke"
    if OS == "mac": return Path.home() / "Library" / "Application Support" / "whatbroke"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "whatbroke"

def take():
    s = Snap(); {"linux": collect_linux, "mac": collect_mac, "windows": collect_windows}[OS](s)
    s.state("disk_used_percent", lambda: round(100 * (lambda u: u.used / ((u.used + u.free) or 1))(shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\" if OS == "windows" else "/"))))
    return {"version": VERSION, "os": OS, "time": time.time(), "good": False, "sections": s.sections, "failed": s.failed}

def write(snap):
    d = home(); d.mkdir(parents=True, exist_ok=True)
    if OS != "windows": os.chmod(d, 0o700)
    path = d / (time.strftime("%Y%m%d-%H%M%S", time.gmtime(snap["time"])) + ".json.gz")
    fd, tmp = tempfile.mkstemp(dir=str(d), suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f: f.write(gzip.compress(json.dumps(snap).encode()))
        os.replace(tmp, path)
    except BaseException:
        try: os.unlink(tmp)
        except OSError: pass
        raise
    return path

def load_all():
    out = []
    for p in sorted(home().glob("*.json.gz")):
        try:
            s = json.loads(gzip.decompress(p.read_bytes()))
            if s["version"] == VERSION and s["os"] == OS and isinstance(s["sections"], dict): float(s["time"]); out.append(s)
        except Exception: print("note: skipped a damaged snapshot: %s" % p.name, file=sys.stderr)
    return sorted(out, key=lambda s: s["time"])

def prune(now=None):
    """Keep everything for 14 days, then one a week for half a year. Snapshots marked good stay."""
    now, seen = now or time.time(), set()
    for p in sorted(home().glob("????????-??????.json.gz")):
        t = dt.datetime.strptime(p.name[:15], "%Y%m%d-%H%M%S").replace(tzinfo=dt.timezone.utc).timestamp()
        week = int(t // (7 * DAY))
        if now - t < 14 * DAY: continue
        if now - t < 183 * DAY and week not in seen: seen.add(week); continue
        try:
            if json.loads(gzip.decompress(p.read_bytes())).get("good"): continue
        except Exception: pass
        p.unlink()

# ==================================================================== compare
QUIET = {"state.boot_id"}
class Change:
    def __init__(self, section, key, old, new, after=None, by=None):
        self.section, self.key, self.old, self.new, self.after, self.by = section, key, old, new, after, by
        self.score, self.why, self.also = 0.0, [], []
    def text(self):
        k = "%s: %s" % (self.section, self.key)
        if self.section in ("config", "startup") and self.old and self.new: return k + " was edited"
        if self.old is None: return k + " appeared" + ("" if self.section in ("module", "log", "config", "startup") else " (%s)" % self.new)
        if self.new is None: return k + " is gone" + ("" if self.section in ("module", "log", "config", "startup") else " (was %s)" % self.old)
        return "%s: %s -> %s" % (k, self.old, self.new)

def meaningful(sec, old, new):
    if old == new: return False
    if sec == "log": return old is None                        # only brand new errors matter
    if sec == "boot time": return (new or 0) - (old or 0) >= 2 and (new or 0) > 1.5 * (old or 0)
    return True

def num(x):
    """A number, or None. A damaged or hand-edited snapshot must never crash the tool."""
    if isinstance(x, bool) or not isinstance(x, (int, float, str)): return None
    try: return float(x)
    except (TypeError, ValueError): return None

def compare(a, b):
    """Returns (changes, sections that could not be compared)."""
    out, blind = [], []
    for sec in sorted(set(a["sections"]) | set(b["sections"])):
        A, B = a["sections"].get(sec), b["sections"].get(sec)
        if not isinstance(A, dict) or not isinstance(B, dict):
            blind.append(sec); continue
        for k in sorted(set(A) | set(B), key=str):
            if "%s.%s" % (sec, k) in QUIET: continue
            old, new = A.get(k), B.get(k)
            if sec == "state":
                if old is None or new is None: continue        # unknown is not a change
                o, n = num(old), num(new)
                if k in ("boot_seconds", "disk_used_percent", "sound_volume") and (o is None or n is None): continue
                if k == "boot_seconds" and abs(n - o) < max(5, .4 * o): continue
                if k == "disk_used_percent" and (n < 95 or n - o < 2): continue
                if k == "sound_volume" and n > 0: continue
            if sec == "service" and old in ("Auto, Stopped", "Auto, Start Pending") and new == "Auto, Running": continue   # Windows is still waking up
            if meaningful(sec, old, new): out.append(Change(sec, k, old, new))
    return out, blind

def history(change, snaps):
    """When did the new value first show up, and how often does this thing change anyway?"""
    vals = [(s["time"], s["sections"][change.section].get(change.key)) for s in snaps if change.section in s["sections"]]
    flips = sum(1 for x, y in zip(vals, vals[1:]) if x[1] != y[1])
    after = by = None
    for (t0, _), (t1, v1) in zip(reversed(vals[:-1]), reversed(vals[1:])):   # walk back over the current run
        if v1 != change.new: break
        after, by = t0, t1
        if _ != change.new: break
    return after, by, flips, max(1, len(vals) - 1)

# ==================================================================== is it working?
def health(topic, s):
    """True / False / None (cannot tell)"""
    st = s["sections"].get("state", {})
    if topic == "wifi":
        if st.get("wifi_adapter") == "no": return False
        if str(st.get("wifi_radio", "on")).startswith("off") or st.get("wifi_link") == "down": return False
        if st.get("wifi_link") == "up": return st.get("internet_route") != "no"
    if topic == "sound":
        if st.get("sound_device") == "no" or st.get("sound_muted") == "yes" or st.get("sound_volume") == 0 or st.get("sound_output") in ("auto_null", "none"): return False
        if st.get("sound_device") == "yes": return True
    return None

def right_now(topic, s):
    """Plain problems visible in this snapshot alone, no history needed: (message, what to do, state key)"""
    st, sv, out = s["sections"].get("state", {}), s["sections"].get("service", {}), []
    low = {k.lower().replace(".service", ""): str(v).lower() for k, v in sv.items()}
    def stopped(names, label):
        for n in names:
            v = low.get(n, "")
            if "failed" in v or "stopped" in v or ("inactive" in v and "enabled" in v): out.append(("The %s service (%s) is not running." % (label, n), "Restart the computer. If it stops again, look at why this service fails.", None))
    if topic in ("wifi", "any"):
        r = str(st.get("wifi_radio", "on"))
        if r.startswith("off"):
            out.append(("The wifi radio is %s." % r, {"off by hardware switch": "Look for a wifi switch or an Fn key on the laptop.", "off by software": "Turn wifi on in the system menu, and turn airplane mode off.",
                        }.get(r, "Enable the wifi adapter in Settings > Network > Advanced network settings."), "wifi_radio"))
        elif topic == "wifi" and st.get("wifi_adapter") == "no": out.append(("The computer does not see any wifi adapter.", "This is a missing driver, a switched off device or broken hardware. Changes below may show which.", None))
        stopped(("networkmanager", "dhcp") if topic == "any" and st.get("wifi_adapter") == "no" else ("networkmanager", "wlansvc", "dhcp"), "network")   # no wifi card, no wifi alarm
    if topic in ("sound", "any"):
        if st.get("sound_muted") == "yes": out.append(("Sound is muted.", "Unmute it.", "sound_muted"))
        elif st.get("sound_volume") == 0: out.append(("The volume is at 0%.", "Turn it up.", "sound_volume"))
        if topic == "sound" and st.get("sound_device") == "no": out.append(("The computer does not see any sound device.", "This is a missing driver or broken hardware. Changes below may show which.", None))
        if st.get("sound_output") == "auto_null": out.append(("Sound goes to a dummy output, not to a real device.", "The sound driver did not load. Changes below may show why.", None))
        stopped(("audiosrv", "audioendpointbuilder"), "sound")
    if (num(st.get("disk_used_percent")) or 0) >= 98: out.append(("The system disk is %s%% full. That can break almost anything." % st["disk_used_percent"], "Free some space.", "disk_used_percent"))
    return out

# ==================================================================== who did it?
RULES = {
 "wifi": [(3.0, r"wi-?fi|wlan|wireless|802\.11|iwlwifi|ath\d+k|brcm|broadcom|rtl8\d|rtl_|rtw\d|rtw_|mt76|mt79|cfg80211|mac80211|bcmwl|airport", "it is about wifi"),
          (2.5, r"network-?manager|wpa_?supplicant|\biwd\b|connman|netplan|rfkill|dhcp|nlasvc|netprofm|networkd|regdb|^config:.*networkmanager", "it manages network connections"),
          (2.2, r"modprobe\.d|modules-load", "it can stop a driver from loading"),
          (2.0, r"firmware", "wifi chips need firmware files"),
          (1.5, r"\bdns|resolv|vpn|wireguard|\bwg\b|firewall|\bufw\b|nftables|iptables|/hosts$|proxy|tailscale|zerotier|snitch|wintun|antivirus|kaspersky|norton|avast|mcafee", "it can block or redirect network traffic"),
          (1.0, r"^driver: net|network device|network port|net: ", "it is a network driver")],
 "sound": [(3.0, r"pipewire|wireplumber|pulse|\balsa|asound|\bsnd_|sof-|audiosrv|audioendpoint|audio|sound|\bjack2?d?\b|realtek.*definition", "it is about sound"),
           (2.2, r"modprobe\.d|modules-load", "it can stop a driver from loading"), (1.5, r"bluez|bluetooth", "it handles bluetooth headphones"), (1.2, r"firmware", "sound chips can need firmware files")],
 "boot": [(3.0, r"grub|initramfs|dracut|mkinitcpio|fstab|crypttab|plymouth|bootloader|boot option|com\.apple\.boot", "it is part of starting up"),
          (2.0, r"^startup:|^boot time:|^service: .*(enabled|auto)", "it runs when the computer starts"),
          (1.5, r"snapd|\bsystemd\b|cloud-init|^driver: |storage device|antivirus|kaspersky|norton|avast|mcafee", "it can slow down starting up")],
 "any": [(1.0, r"", "it changed")],
}
WEIGHT = {"kernel": 3.0, "system": 3.0, "driver": 2.6, "device problem": 2.6, "system extension": 2.4, "boot option": 2.2, "update": 2.0, "config": 1.7, "service": 1.6, "user service": 1.6,
          "startup": 1.3, "package": 1.2, "brew": .8, "snap": .7, "flatpak": .4, "boot time": 1.5, "module": .6, "hardware": .6}
CORE = {"kernel": "wifi, sound and startup all depend on the kernel", "system": "a system update replaces drivers and settings", "update": "a system update can replace drivers and settings"}
DULL = re.compile(r"-dev\b|-doc\b|-dbg|-headers|^package: (fonts-|python3-|perl|ruby|golang|language-pack|libreoffice|texlive)|theme|wallpaper|locale|-l10n|dictionar", re.I)
KPKG = re.compile(r"^(linux-(image|modules|headers|tools|generic|libc)|kernel(-|$)|linux(-lts|-zen|-hardened)?$)")
# Changes that sit there doing nothing until the computer starts again.
SLEEPS_UNTIL_BOOT = re.compile(r"modprobe\.d|modules-load|/etc/fstab|crypttab|initramfs|dracut|mkinitcpio|grub|^boot option:|^kernel:|^startup:|^config:.*(systemd/system|rc\.local|environment)", re.I)
ONOFF = re.compile(r"enabled|disabled|masked|^auto|^manual|^demand|^boot|^system", re.I)

def boot_of(s): return s["sections"].get("state", {}).get("boot_id")

def restarted(a, b):
    """Did the computer restart between these two snapshots? None = cannot tell."""
    x, y = boot_of(a), boot_of(b)
    return None if x is None or y is None else x != y

def sleeps_until_boot(c):
    """Would this change only take effect after a restart?"""
    name = "%s: %s" % (c.section, c.key)
    if SLEEPS_UNTIL_BOOT.search(name): return True
    # a service switched on or off keeps running as it is until the next start
    return c.section in ("service", "user service") and bool(ONOFF.search(str(c.old))) and bool(ONOFF.search(str(c.new)))

def rank(topic, changes, snaps, base, now):
    """Score each change: is it about the topic, how central is it, and did it happen right before things broke?"""
    between = [s for s in snaps if base["time"] <= s["time"] <= now["time"]]
    seen_good = [s["time"] for s in between if health(topic, s) or (s.get("good") and s is not now)]
    last_good = max(seen_good or [base["time"]])
    first_bad = min([s["time"] for s in between if s["time"] > last_good and health(topic, s) is False] or [now["time"]])
    known = bool(seen_good) and health(topic, now) is False     # we saw it work, and we see it broken
    # Did a restart happen at the moment things went bad? Then everything that was waiting
    # for a restart took effect at once, so "it changed right then" singles nobody out.
    at_bad = [s for s in between if s["time"] == first_bad]
    before_bad = [s for s in between if s["time"] < first_bad]
    boot_broke = bool(at_bad and before_bad) and restarted(before_bad[-1], at_bad[0]) is True
    chip = str(now["sections"].get("state", {}).get("wifi_driver") or base["sections"].get("state", {}).get("wifi_driver") or "").lower() if topic == "wifi" else ""
    new_kernel = any(c.section == "kernel" for c in changes)
    errors = " ".join(c.key.lower() for c in changes if c.section == "log")
    suspects, clues = [], []
    for c in changes:
        name = "%s: %s" % (c.section, c.key)
        hay = name + (" " + str(c.new) if c.section in ("service", "driver") else "")
        rel, why = 0, ""
        if c.section in CORE: rel, why = 2.0, CORE[c.section]
        for w, pat, reason in RULES[topic]:
            if w > rel and re.search(pat, hay, re.I): rel, why = w, reason
        if chip and (chip in name.lower() or chip in str(c.old).lower() or chip in str(c.new).lower()): rel, why = 4.0, "it is the driver your wifi card uses"
        if not rel: continue
        c.after, c.by, flips, chances = history(c, snaps)
        if c.section in ("state", "log"): clues.append(c); continue
        if c.section == "module" and topic == "any": continue
        score = WEIGHT.get(c.section, 1.0) * rel; c.why = [why]
        if DULL.search(name): score *= .12
        elif c.section == "package" and re.search(r"^package: lib", name): score *= .7
        if c.section == "package" and KPKG.match(c.key): score *= .3
        if c.section in ("driver", "service", "user service", "device problem") and re.search(r"NO DRIVER|failed|Stopped|Disabled|masked", str(c.new)): score *= 2; c.why.append("it is not working now")
        elif c.section == "driver" and c.new is None: score *= 1.5; c.why.append("it is missing now")
        if flips > 2 and flips / chances > .3: score *= .3; c.why.append("but it changes often, so it is less suspicious")
        waited = boot_broke and sleeps_until_boot(c) and c.by is not None and c.by <= first_bad
        if waited: score *= 1.7; c.why.append("it only takes effect after a restart, and the computer restarted right when the trouble began")
        if known and c.after is not None and c.by is not None:
            if c.after >= first_bad: score *= .1; c.why.append("but it changed after the trouble began")
            elif c.by == first_bad and len(between) > 2:
                # at a restart everything queued takes effect at once, so timing names no one
                score *= 1.15 if boot_broke else 1.6
                c.why.append("it changed at the restart, with everything else" if boot_broke else "it changed right when the trouble began")
        word = re.sub(r"[^a-z0-9_]", " ", c.key.lower()).split()
        if errors and any(len(w) > 4 and w in errors for w in word) and c.section != "module": score *= 1.3; c.why.append("new error messages mention it")
        c.score = score; suspects.append(c)
    # one update often brings many packages with the same version: show it as one suspect
    groups, out = {}, []
    for c in sorted(suspects, key=lambda c: (-c.score, len(c.key), c.key)):
        g = (c.section, c.old, c.new) if c.section in ("package", "brew") and c.old and c.new else (c.section, c.key)
        if g in groups: groups[g].also.append(c.key)
        else: groups[g] = c; out.append(c)
    return out, clues, (last_good, first_bad, known)

def advice(c):
    a = {
     "linux": {"kernel": "Restart, open 'Advanced options' in the boot menu and pick the older kernel. If that fixes it, this was the cause.",
               "package": "See what was installed that day in /var/log/apt/history.log (Debian, Ubuntu), 'dnf history' (Fedora) or /var/log/pacman.log (Arch), then go back to the old version.",
               "driver": "Check that the driver loads: sudo dmesg | grep -i firmware", "service": "See why: systemctl status '%s'" % c.key, "user service": "See why: systemctl --user status '%s'" % c.key,
               "config": "Open this file and check the last edit.", "snap": "Go back: sudo snap revert %s" % c.key, "module": "Check it: modinfo %s" % c.key, "boot option": "Check /etc/default/grub.",
               "boot time": "See what it waits for: systemd-analyze critical-chain"},
     "windows": {"driver": "Device Manager > this device > Properties > Driver > Roll Back Driver.", "update": "Settings > Windows Update > Update history > Uninstall updates > %s." % c.key,
                 "system": "Settings > System > Recovery shows if you can go back.", "service": "Open services.msc, find it, start it and set it back to how it was.", "package": "Uninstall it in Settings > Apps, or install the old version.",
                 "startup": "Task Manager > Startup apps: turn it off and restart.", "device problem": "Device Manager: open the device and read the error.", "config": "Open this file as administrator and check the last edit."},
     "mac": {"system": "Check for a newer fix in System Settings > General > Software Update. Going back means restoring from a backup.", "update": "Check for a newer fix in System Settings > General > Software Update.",
             "driver": "Look for an update from the maker of this driver, or remove its app.", "system extension": "System Settings > General > Login Items & Extensions: turn it off and test.", "package": "Quit or remove this app and test.",
             "startup": "System Settings > General > Login Items & Extensions: turn it off and restart.", "config": "Open this file and check the last edit.", "brew": "See 'brew info %s' for older versions." % c.key},
    }[OS].get(c.section)
    return a or "Undo this change if you can, then test again."

# ==================================================================== talk
def when(t, now=None):
    d, n = dt.datetime.fromtimestamp(t), dt.datetime.fromtimestamp(now or time.time())
    days = (n.date() - d.date()).days
    return ("today" if days == 0 else "yesterday" if days == 1 else "%s %s %d" % (d.strftime("%a"), d.strftime("%b"), d.day)) + d.strftime(" %H:%M")

def parse_since(text, now=None):
    now = now or time.time(); t = text.strip().lower(); mid = dt.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    m = re.fullmatch(r"(\d+)\s*(h|d|w)", t)
    if m: return now - int(m[1]) * {"h": HOUR, "d": DAY, "w": 7 * DAY}[m[2]]
    if t == "today": return mid.timestamp()
    if t == "yesterday": return (mid - dt.timedelta(days=1)).timestamp()
    names = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    if t[:3] in names and (t in names or t in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")):
        return (mid - dt.timedelta(days=(mid.weekday() - names.index(t[:3])) % 7 or 7)).timestamp()
    try: return dt.datetime.strptime(t, "%Y-%m-%d").timestamp()
    except ValueError: raise SystemExit("I do not understand --since %s. Try 3d, 12h, yesterday, monday or 2026-12-20." % text)

def widen_for_restart(chosen, old, now):
    """A change made before a restart only bites after it. If the computer restarted since the
    snapshot we picked, go back to the start of that run, or the guilty change stays invisible."""
    if restarted(chosen, now) is not True: return chosen, ""
    same_run = [s for s in old if boot_of(s) == boot_of(chosen)]
    first = same_run[0] if same_run else chosen
    if first["time"] >= chosen["time"]: return chosen, ""
    return first, " and the computer restarted since, so I went back to the start of that run"

def pick_base(topic, old, now, since=None):
    """Which earlier snapshot was still fine? Returns (snapshot, reason)."""
    if not old: return None, ""
    if since is not None:
        before = [s for s in old if s["time"] <= since]
        return (before[-1] if before else old[0]), "you asked for it" if before else "the oldest one I have"
    if topic == "boot":
        sec = num(now["sections"].get("state", {}).get("boot_seconds"))
        fast = [s for s in old if sec and (b := num(s["sections"].get("state", {}).get("boot_seconds"))) and sec > b * 1.4 and sec - b >= 5]
        if fast: return fast[-1], "starting up was faster then (%s s, now %s s)" % (fast[-1]["sections"]["state"]["boot_seconds"], now["sections"]["state"]["boot_seconds"])
    ok = [s for s in old if s.get("good") or health(topic, s)]
    if health(topic, now) is False and ok:
        why = "you marked it good" if ok[-1].get("good") else "%s worked then" % topic
        pick, extra = widen_for_restart(ok[-1], old, now)
        return pick, why + extra
    good = [s for s in old if s.get("good")]
    if good: return good[-1], "you marked it good"
    day = [s for s in old if now["time"] - s["time"] >= 20 * HOUR]
    return (day[-1], "about a day or more ago") if day else (old[0], "the oldest one I have")

def report(topic, old, now, since=None, limit=4):
    L, t = [], now["time"]
    st = right_now(topic, now)
    if st:
        L.append("SEEN RIGHT NOW")
        for msg, fix, key in st:
            hist = [s for s in old if key in s["sections"].get("state", {})] if key else []
            differs = [s for s in hist if s["sections"]["state"][key] != now["sections"]["state"][key]]
            L += ["  ! " + msg + (" It was different %s." % when(differs[-1]["time"], t) if differs else ""), "    Try: " + fix]
        L.append("")
    base, reason = pick_base(topic, old, now, since)
    if not base:
        L.append("This is the first snapshot, so there is nothing to compare with yet.")
        L.append("Run 'whatbroke schedule on' so I can help next time.")
        return "\n".join(L)
    changes, blind = compare(base, now)
    suspects, clues, (good_t, bad_t, known) = rank(topic, changes, old + [now], base, now)
    L.append("Compared with %s (%s)." % (when(base["time"], t), reason))
    if known and good_t < bad_t: L.append("Trouble began between %s and %s." % (when(good_t, t), when(bad_t, t)))
    elif topic in ("wifi", "sound") and health(topic, now): L.append("Note: %s looks fine to me right now. If it is not, tell me when it last worked: --since 3d" % topic)
    elif topic == "boot" and "boot_seconds" not in now["sections"].get("state", {}):
        L.append("Note: I cannot measure startup time here" + (" (Windows may need 'Run as administrator' for that)." if OS == "windows" else "."))
    L.append("")
    strong = [c for c in suspects if c.score >= 1.0][:limit]
    if not strong: L.append("No suspicious change found." + (" The problem above is the likely cause." if st else " It may be hardware, the router, or something I do not record."))
    else:
        clear = strong[0].score >= 5 and (len(strong) == 1 or strong[0].score >= 1.5 * strong[1].score)
        L.append("SUSPECTS (most likely first)" if len(strong) > 1 else "SUSPECT")
        for i, c in enumerate(strong, 1):
            tag = "  <- most likely" if i == 1 and clear and not st else ""
            L.append("  %d. %s%s" % (i, c.text(), tag))
            if c.also: L.append("     same update: %s%s" % (", ".join(c.also[:3]), " and %d more" % (len(c.also) - 3) if len(c.also) > 3 else ""))
            if c.by: L.append("     changed between %s and %s" % (when(c.after, t), when(c.by, t)))
            L.append("     why: " + "; ".join(c.why)); 
            if i <= 2: L.append("     try: " + advice(c))
        if not clear and len(strong) > 1: L.append("  No single clear winner. Test them one at a time, from the top.")
    if clues:
        L += ["", "CLUES (signs of the trouble, not the cause)"]
        L += ["  - " + ("new error: " + c.key if c.section == "log" else c.key.replace("_", " ") + ": %s -> %s" % (c.old, c.new)) for c in sorted(clues, key=lambda c: c.section != "state")[:5]]
    rest = len(changes) - len(clues) - sum(1 + len(c.also) for c in strong)
    L.append("")
    if rest > 0: L.append("%d other changes look less related. See them: whatbroke diff" % rest)
    if blind: L.append("I could not compare: " + ", ".join(blind))
    return "\n".join(L)

# ==================================================================== schedule
def me(): return [sys.executable, str(Path(__file__).resolve())]
def schedule(action):
    cmd = me() + ["snap", "--quiet"]
    if OS == "linux":
        d = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user"; svc, tim = d / "whatbroke.service", d / "whatbroke.timer"
        if action == "on":
            d.mkdir(parents=True, exist_ok=True)
            q = " ".join('"%s"' % x.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") for x in cmd)
            svc.write_text("[Unit]\nDescription=whatbroke snapshot\n\n[Service]\nType=oneshot\nNice=15\nExecStart=%s\n" % q)
            tim.write_text("[Unit]\nDescription=whatbroke snapshot every 6 hours\n\n[Timer]\nOnCalendar=*-*-* 00/6:00:00\nPersistent=true\nRandomizedDelaySec=300\n\n[Install]\nWantedBy=timers.target\n")
            run(["systemctl", "--user", "daemon-reload"]); run(["systemctl", "--user", "enable", "--now", "whatbroke.timer"])
        elif action == "off":
            if tim.exists(): run(["systemctl", "--user", "disable", "--now", "whatbroke.timer"])
            for f in (svc, tim):
                if f.exists(): f.unlink()
            run(["systemctl", "--user", "daemon-reload"])
        on = tim.exists()
    elif OS == "mac":
        f = Path.home() / "Library" / "LaunchAgents" / "local.whatbroke.plist"; dom = "gui/%d" % os.getuid()
        if action in ("on", "off") and f.exists():
            try: run(["launchctl", "bootout", dom + "/local.whatbroke"])
            except RuntimeError: pass
        if action == "on":
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(plistlib.dumps({"Label": "local.whatbroke", "ProgramArguments": cmd, "StartInterval": 6 * HOUR, "RunAtLoad": True, "ProcessType": "Background"}))
            run(["launchctl", "bootstrap", dom, str(f)])
        elif action == "off" and f.exists(): f.unlink()
        on = f.exists()
    else:
        pyw = Path(sys.executable).with_name("pythonw.exe"); exe = str(pyw if pyw.exists() else sys.executable)
        if action == "on": run(["schtasks", "/Create", "/F", "/TN", "whatbroke", "/SC", "HOURLY", "/MO", "6", "/TR", '"%s" "%s" snap --quiet' % (exe, cmd[1])])
        elif action == "off":
            try: run(["schtasks", "/Delete", "/F", "/TN", "whatbroke"])
            except RuntimeError: pass
        try: run(["schtasks", "/Query", "/TN", "whatbroke"]); on = True
        except RuntimeError: on = False
    print("Automatic snapshots are %s." % ("ON, every 6 hours. Do not move this folder, or run 'schedule on' again after moving it" if on else "OFF"))

# ==================================================================== demo
def demo_snaps(now=None):
    """Four made-up days. The real cause is a wifi driver change on day three."""
    now = now or time.time(); out = []
    drv = {"linux": ("package", "linux-firmware-intel-wireless", "20260901-1", "20261220-1"), "mac": ("system extension", "com.example.netfilter", None, "2.0/2.0"), "windows": ("driver", "NET: Intel(R) Wi-Fi 6 AX201 160MHz", "23.40.0.4", "23.90.0.2")}[OS]
    for i, h in enumerate((80, 56, 32, 0)):
        bad = i >= 2
        sec = {"package": {"firefox": "146.%d" % i, "gimp": "3.0" if i else "2.9", "vlc": "3.0.21"}, "log": {"wifi adapter failed to start": 4} if bad else {},
               "state": {"wifi_adapter": "yes", "wifi_radio": "on", "wifi_link": "down" if bad else "up", "internet_route": yn(not bad)}, "config": {"/etc/hosts": "aa" if i < 3 else "bb"}}
        v = drv[3] if bad else drv[2]
        sec.setdefault(drv[0], {}).update({drv[1]: v} if v else {})
        out.append({"version": VERSION, "os": OS, "time": now - h * HOUR, "good": False, "sections": sec, "failed": {}})
    return out

# ==================================================================== main
def main(argv=None):
    for f in (sys.stdout, sys.stderr):
        if f is not None and hasattr(f, "reconfigure"): f.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(prog="whatbroke", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, usage="whatbroke <command>")
    sub = ap.add_subparsers(dest="cmd", metavar="")
    p = sub.add_parser("snap"); p.add_argument("--quiet", action="store_true")
    p = sub.add_parser("why"); p.add_argument("topic", nargs="?", default="any", choices=TOPICS); p.add_argument("--since")
    p = sub.add_parser("diff"); p.add_argument("--since")
    p = sub.add_parser("schedule"); p.add_argument("action", nargs="?", default="status", choices=("on", "off", "status"))
    for n in ("good", "list", "demo"): sub.add_parser(n)
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in TOPICS: argv.insert(0, "why")          # "whatbroke wifi" is short for "whatbroke why wifi"
    a = ap.parse_args(argv)
    if not a.cmd: print(__doc__); return 0
    if a.cmd == "schedule": schedule(a.action); return 0
    if a.cmd == "demo":
        s = demo_snaps(); print("MADE-UP EXAMPLE, not your computer.\n\n$ whatbroke wifi\n\n" + report("wifi", s[:-1], s[-1])); return 0
    since = parse_since(a.since) if getattr(a, "since", None) else None
    old = load_all()
    if a.cmd == "list":
        for s in old:
            print("%-18s wifi %-4s sound %-4s %s" % (when(s["time"]), *({True: "ok", False: "BAD", None: "?"}[health(t, s)] for t in ("wifi", "sound")), "marked good" if s.get("good") else ""))
        print("%d snapshots in %s" % (len(old), home())); return 0
    if not getattr(a, "quiet", False): print("Looking at this computer..." + (" (up to a minute)" if OS != "linux" else ""), file=sys.stderr)
    now = take(); now["good"] = a.cmd == "good"
    path = write(now); prune()
    if a.cmd in ("snap", "good"):
        if not getattr(a, "quiet", False):
            print("Snapshot saved%s: %d things recorded." % (" and marked good" if now["good"] else "", sum(len(v) for v in now["sections"].values())))
            for k, v in sorted(now["failed"].items()): print("  could not read %s (%s)" % (k, v.splitlines()[0][:90] if v else "?"))
    elif a.cmd == "why": print(report(a.topic, old, now, since))
    elif a.cmd == "diff":
        base, reason = pick_base("any", old, now, since)
        if not base: print("Only one snapshot so far. Nothing to compare."); return 0
        ch, blind = compare(base, now); print("%d changes since %s (%s)" % (len(ch), when(base["time"]), reason))
        for c in ch: print("  " + c.text())
        if blind: print("Could not compare: " + ", ".join(blind))
    return 0

if __name__ == "__main__":
    try: sys.exit(main())
    except KeyboardInterrupt: sys.exit(130)
    except BrokenPipeError: os._exit(0)
    except (RuntimeError, OSError, subprocess.SubprocessError) as e: sys.exit("whatbroke: %s" % e)
