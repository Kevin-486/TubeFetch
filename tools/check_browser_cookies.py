"""List Chrome/Edge profiles and report readable cookie DBs + YouTube auth cookie counts."""
from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

LOCAL = Path(os.environ.get("LOCALAPPDATA", ""))
BROWSERS = {
    "chrome": LOCAL / "Google" / "Chrome" / "User Data",
    "edge": LOCAL / "Microsoft" / "Edge" / "User Data",
}
AUTH = {"SAPISID", "LOGIN_INFO", "__Secure-3PSID", "__Secure-3PAPISID", "SID", "HSID", "SSID"}

for name, root in BROWSERS.items():
    print(f"=== {name} ({root}) ===")
    if not root.exists():
        print("  not installed")
        continue
    for prof in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not prof.is_dir():
            continue
        if prof.name not in ("Default",) and not prof.name.startswith("Profile "):
            continue
        db = prof / "Network" / "Cookies"
        if not db.exists():
            print(f"  {prof.name}: no Cookies DB")
            continue
        tmp = Path(tempfile.mkdtemp(prefix="cookieprobe_"))
        dst = tmp / "cookies.db"
        try:
            shutil.copyfile(db, dst)
            con = sqlite3.connect(f"file:{dst}?mode=ro", uri=True)
            rows = con.execute("select host_key, name, length(encrypted_value) from cookies where host_key like '%youtube.com%' or host_key like '%google.com%'").fetchall()
            con.close()
            auth = {r[1] for r in rows if r[1] in AUTH}
            yt = [r for r in rows if "youtube.com" in r[0]]
            print(f"  {prof.name}: readable, youtube_cookies={len(yt)}, auth_cookies_present={sorted(auth)}, size={db.stat().st_size}")
        except Exception as exc:  # noqa: BLE001
            print(f"  {prof.name}: LOCKED/UNREADABLE ({type(exc).__name__}: {str(exc)[:90]}) size={db.stat().st_size}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
