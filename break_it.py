"""Breaks a real throw-away GitHub machine on purpose, then checks that whatbroke names the cause.

Never run this on your own computer. It refuses to start outside GitHub Actions."""
import os, subprocess, sys

if os.environ.get("GITHUB_ACTIONS") != "true": sys.exit("Only for throw-away GitHub machines. Nothing was changed.")
tool = lambda *a: subprocess.run([sys.executable, "whatbroke.py", *a], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                                 env={**os.environ, "PYTHONIOENCODING": "utf-8"}).stdout
sh = lambda *a, **k: subprocess.run(a, check=True, **k)
root_write = lambda path, text: sh("sudo", "tee", path, input=text.encode(), stdout=subprocess.DEVNULL)

if sys.platform == "win32":
    topic, cause = "sound", "audiosrv"
    sh("sc.exe", "config", "Audiosrv", "start=", "auto"); subprocess.run(["net", "start", "Audiosrv"])
elif sys.platform == "darwin": topic, cause = "boot", "com.example.slowstart"
else: topic, cause = "wifi", "ci-no-wifi.conf"

print(tool("good"))
if sys.platform == "win32":
    sh("sc.exe", "config", "Audiosrv", "start=", "disabled"); sh("net", "stop", "Audiosrv", "/y")
elif sys.platform == "darwin":
    root_write("/Library/LaunchDaemons/com.example.slowstart.plist", '<?xml version="1.0"?><plist version="1.0"><dict><key>Label</key><string>com.example.slowstart</string></dict></plist>')
else: root_write("/etc/modprobe.d/ci-no-wifi.conf", "blacklist iwlwifi\n")

answer = tool(topic); print("$ whatbroke", topic, "\n\n" + answer)
if cause not in answer.lower(): sys.exit("FAIL: whatbroke did not name " + cause)
print("PASS: whatbroke named", cause)
