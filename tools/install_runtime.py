"""Download yt-dlp + required optional dependencies into runtime/pydeps.

Avoids pip's temporary-file handling, which can hit permission problems in
confined environments. Wheels are fetched from PyPI / a PyPI mirror and
unpacked into the application's private runtime directory.
"""
from __future__ import annotations

import html
import io
import json
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPS = ROOT / "runtime" / "pydeps"
WHEELS = ROOT / "runtime" / "wheels-cache"
MIRROR_SIMPLE = "https://pypi.tuna.tsinghua.edu.cn/simple"
PYPI_JSON = "https://pypi.org/pypi"

# Pin the main component, let supporting libraries resolve to the newest
# compatible wheel. These are pure-Python or cp314-win_amd64 wheels.
PACKAGES = [
    ("yt-dlp", "2026.12.12"),
    ("yt-dlp-ejs", "0.9.0"),
    ("bgutil-ytdlp-pot-provider", "2.0.2"),
    ("certifi", None),
    ("brotli", None),
    ("mutagen", None),
    ("pycryptodomex", None),
    ("requests", None),
    ("urllib3", None),
    ("charset-normalizer", None),
    ("idna", None),
    ("websockets", None),
    ("curl-cffi", None),
    ("cffi", None),
    ("pycparser", None),
    ("Pillow", None),
]

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) TubeFetchInstaller/1.0"
PY_MINOR = sys.version_info.minor


def http_get(url: str, retries: int = 7) -> bytes:
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*", "Connection": "close"})
            with urllib.request.urlopen(req, timeout=25) as resp:
                return resp.read()
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1.0 + attempt * 0.8)
    raise RuntimeError(f"GET failed: {url}: {last!r}")


def version_key(version: str) -> tuple:
    parts = re.findall(r"\d+", version)
    return tuple(int(p) for p in parts[:5]) + (0,) * (5 - min(5, len(parts)))


def wheel_ok(filename: str) -> bool:
    if not filename.endswith(".whl"):
        return False
    pieces = filename[:-4].split("-")
    if len(pieces) < 5:
        return False
    py_tag, abi_tag, plat_tag = pieces[-3:]
    py_tags = py_tag.split(".")
    abi_tags = abi_tag.split(".")
    plat_tags = plat_tag.split(".")
    if not any(t == "any" or t == "win_amd64" for t in plat_tags):
        return False
    for py in py_tags:
        if py in ("py3", "py2.py3"):
            if "none" in abi_tags:
                return True
            if "abi3" in abi_tags and "win_amd64" in plat_tags:
                return True
        m = re.fullmatch(r"cp3(\d+)", py)
        if m:
            minor = int(m.group(1))
            if minor == PY_MINOR and "none" in abi_tags and "win_amd64" in plat_tags:
                return True
            if minor == PY_MINOR and f"cp3{minor}" in abi_tags and "win_amd64" in plat_tags:
                return True
            if minor <= PY_MINOR and "abi3" in abi_tags and "win_amd64" in plat_tags:
                return True
    return False


def simple_links(package: str) -> list[dict]:
    """Return wheel candidates scraped from the Tsinghua PEP 503 index."""
    try:
        body = http_get(f"{MIRROR_SIMPLE}/{package}/", retries=4).decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        print(f"  mirror index unavailable for {package}: {str(exc)[:100]}")
        return []
    out = []
    for m in re.finditer(r'<a\s+[^>]*href="([^"]+)"[^>]*>([^<]+)</a>', body):
        href, name = html.unescape(m.group(1)), html.unescape(m.group(2)).strip()
        if not name.endswith(".whl"):
            continue
        parts = name[:-4].split("-")
        if len(parts) < 5:
            continue
        out.append({
            "filename": name,
            "version": parts[1],
            "urls": [urllib.parse.urljoin(f"{MIRROR_SIMPLE}/{package}/", href.split("#")[0])],
        })
    return out


def pypi_links(package: str) -> list[dict]:
    try:
        meta = json.loads(http_get(f"{PYPI_JSON}/{package}/json", retries=3))
    except Exception as exc:  # noqa: BLE001
        print(f"  PyPI JSON unavailable for {package}: {str(exc)[:100]}")
        return []
    out = []
    for ver, files in meta.get("releases", {}).items():
        for f in files or []:
            if f.get("yanked") or not f.get("filename", "").endswith(".whl"):
                continue
            out.append({"filename": f["filename"], "version": ver, "urls": [f["url"]]})
    return out


def install(package: str, pinned: str | None) -> None:
    candidates = pypi_links(package) + simple_links(package)
    if not candidates:
        raise RuntimeError(f"No package metadata available for {package}")
    by_filename: dict[str, dict] = {}
    for c in candidates:
        if not wheel_ok(c["filename"]):
            continue
        if pinned is not None and version_key(c["version"]) != version_key(pinned):
            continue
        entry = by_filename.setdefault(c["filename"], {"filename": c["filename"], "version": c["version"], "urls": []})
        for u in c["urls"]:
            if u not in entry["urls"]:
                entry["urls"].append(u)
    viable = [e for e in by_filename.values() if e["urls"]]
    if not viable:
        all_files = sorted({c["filename"] for c in candidates})
        raise RuntimeError(f"No compatible wheel for {package}=={pinned}: {all_files[:6]}")
    wheel = max(viable, key=lambda e: (version_key(e["version"]), e["urls"][0].startswith("https://files.pythonhosted.org")))
    version = wheel["version"]
    WHEELS.mkdir(parents=True, exist_ok=True)
    target = WHEELS / wheel["filename"]
    if not target.exists() or target.stat().st_size < 200:
        last = None
        for url in wheel["urls"]:
            for attempt in range(4):
                try:
                    print(f"Downloading {wheel['filename']} from {urllib.parse.urlparse(url).netloc} (try {attempt + 1})")
                    data = http_get(url, retries=1)
                    if len(data) < 200 or not data.startswith(b"PK"):
                        raise RuntimeError(f"not a wheel ({len(data)} bytes)")
                    target.write_bytes(data)
                    last = None
                    break
                except Exception as exc:  # noqa: BLE001
                    last = exc
                    time.sleep(1.5)
            if target.exists() and target.stat().st_size > 200:
                break
        if not target.exists() or target.stat().st_size <= 200:
            raise RuntimeError(f"download failed for {wheel['filename']}: {last!r}")
    print(f"Installing  {package}=={version}  ({target.stat().st_size / 1048576:.1f} MiB)")
    DEPS.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(target.read_bytes())) as zf:
        tops = {n.split("/", 1)[0] for n in zf.namelist()}
        # Remove previous versions of top-level packages and their dist-info.
        for top in tops:
            if top.endswith(".data"):
                continue
            old = DEPS / top
            if old.is_dir():
                shutil.rmtree(old, ignore_errors=True)
            elif old.exists():
                old.unlink()
        for item in zf.infolist():
            if item.is_dir():
                continue
            name = item.filename
            if name.startswith("/") or ".." in Path(name).parts:
                raise RuntimeError(f"Unsafe wheel member: {name}")
            if name.split("/", 1)[0].endswith(".data"):
                continue
            dest = DEPS / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(item) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)


def main() -> int:
    wanted = {a.lower() for a in sys.argv[1:] if not a.startswith("-")}
    failures = []
    for package, pinned in PACKAGES:
        if wanted and package.lower() not in wanted:
            continue
        try:
            install(package, pinned)
        except Exception as exc:  # noqa: BLE001
            print(f"FAILED {package}: {exc}", file=sys.stderr)
            failures.append(package)
    print(f"\nRuntime installed to {DEPS}" + (f" (failed: {failures})" if failures else ""))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
