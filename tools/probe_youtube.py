"""Probe whether yt-dlp can extract YouTube metadata with the bundled runtime."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYDEPS = ROOT / "runtime" / "pydeps"
PY = sys.executable
URL = sys.argv[1] if len(sys.argv) > 1 else "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
BROWSER = sys.argv[2] if len(sys.argv) > 2 else ""

env = os.environ.copy()
env["PYTHONPATH"] = str(PYDEPS)
env["PYTHONIOENCODING"] = "utf-8"

cmd = [
    PY, "-m", "yt_dlp",
    "-J", "--skip-download", "--no-warnings",
    "--js-runtimes", "node",
    "--socket-timeout", "25",
    "--retries", "3",
    "--extractor-retries", "2",
    "--cache-dir", str(ROOT / "runtime" / "yt-dlp-cache"),
    "--verbose",
]
if BROWSER:
    cmd += ["--cookies-from-browser", BROWSER]
cmd.append(URL)

print("COMMAND:", " ".join(cmd))
print("PYDEPS:", PYDEPS)
try:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=240)
except subprocess.TimeoutExpired as exc:
    print("TIMEOUT", exc)
    sys.exit(124)

print("EXIT:", proc.returncode)
print("=== STDERR (tail) ===")
print("\n".join(proc.stderr.splitlines()[-80:]))
print("=== STDOUT (summary) ===")
try:
    data = json.loads(proc.stdout)
except Exception:
    print(proc.stdout[:4000])
    sys.exit(0 if proc.returncode == 0 else proc.returncode)
if not isinstance(data, dict):
    print("Unexpected JSON:", str(data)[:1000])
    sys.exit(1)
print("id:", data.get("id"))
print("title:", data.get("title"))
print("uploader:", data.get("uploader"))
print("duration:", data.get("duration"))
print("is_live:", data.get("is_live"))
print("format_count:", len(data.get("formats") or []))
print("client:", (data.get("extractor") or ""))
print("subtitles:", list((data.get("subtitles") or {}).keys())[:8])
print("thumbnail:", "yes" if data.get("thumbnail") else "no")
if proc.returncode != 0:
    sys.exit(proc.returncode)
for f in (data.get("formats") or [])[-8:]:
    print(f"  {f.get('format_id')} {f.get('ext')} {f.get('height')} {f.get('acodec')} {f.get('vcodec')} {f.get('filesize') or f.get('filesize_approx')}")
