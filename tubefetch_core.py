"""TubeFetch core: configuration, yt-dlp download manager, cookies, PO tokens, conversion.

This module contains no GUI code.  The Tkinter app (app.py) drives it and polls
task objects for progress, so worker threads never touch Tk widgets directly.
"""
from __future__ import annotations

import copy
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

APP_NAME = "TubeFetch"
APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
RUNTIME_DIR = APP_DIR / "runtime"
PYDEPS_DIR = RUNTIME_DIR / "pydeps"
TOOLS_DIR = APP_DIR / "tools"
CACHE_DIR = RUNTIME_DIR / "yt-dlp-cache"
LOG_FILE = DATA_DIR / "tubefetch.log"
HISTORY_FILE = DATA_DIR / "history.json"
SESSION_FILE = DATA_DIR / "browser_session.json"
POT_LOG_FILE = DATA_DIR / "pot-server.log"
BROWSER_LOG_FILE = DATA_DIR / "browser-launch.log"
THUMBS_DIR = DATA_DIR / "thumbs"

if str(PYDEPS_DIR) not in sys.path:
    sys.path.insert(0, str(PYDEPS_DIR))

for _d in (DATA_DIR, CACHE_DIR, THUMBS_DIR, APP_DIR / "downloads"):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
DETACHED_PROCESS = 0x00000008 if os.name == "nt" else 0
CREATE_NEW_PROCESS_GROUP = 0x00000200 if os.name == "nt" else 0

_LOG_LOCK = threading.Lock()


def log_line(message: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    try:
        with _LOG_LOCK:
            with open(LOG_FILE, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except OSError:
        pass


def atomic_write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Tool discovery
# ---------------------------------------------------------------------------

def _first_existing(candidates: list[Path | str | None]) -> Optional[Path]:
    for cand in candidates:
        if not cand:
            continue
        p = Path(str(cand))
        try:
            if p.is_file():
                return p
        except OSError:
            continue
    return None


def find_node() -> Optional[Path]:
    cands: list[Path | str | None] = [
        RUNTIME_DIR / "node" / "node.exe",
        RUNTIME_DIR / "node" / "bin" / "node",
        RUNTIME_DIR / "node" / "node",
        shutil.which("node"),
        r"D:\Node.js\node.exe",
        os.environ.get("ProgramFiles") and Path(os.environ["ProgramFiles"]) / "nodejs" / "node.exe",
        os.environ.get("ProgramFiles(x86)") and Path(os.environ["ProgramFiles(x86)"]) / "nodejs" / "node.exe",
        os.environ.get("LOCALAPPDATA") and Path(os.environ["LOCALAPPDATA"]) / "Programs" / "nodejs" / "node.exe",
    ]
    return _first_existing(cands)


def find_ffmpeg() -> Optional[Path]:
    cands: list[Path | str | None] = [
        RUNTIME_DIR / "ffmpeg" / "ffmpeg.exe",
        RUNTIME_DIR / "ffmpeg" / "ffmpeg",
        APP_DIR.parent / "CR TubeGet" / "ffmpeg" / "ffmpeg.exe",
        shutil.which("ffmpeg"),
    ]
    return _first_existing(cands)


def find_ffprobe() -> Optional[Path]:
    ff = find_ffmpeg()
    cands: list[Path | str | None] = [
        RUNTIME_DIR / "ffmpeg" / "ffprobe.exe",
        RUNTIME_DIR / "ffmpeg" / "ffprobe",
        ff.with_name("ffprobe.exe") if ff else None,
        ff.with_name("ffprobe") if ff else None,
        shutil.which("ffprobe"),
    ]
    return _first_existing(cands)


def find_browsers() -> list[Path]:
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")
    relay = os.environ.get("RELAY", "")
    cands: list[Path | str | None] = [
        Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(pf86) / "Google" / "Chrome" / "Application" / "chrome.exe",
        (Path(local) / "Google" / "Chrome" / "Application" / "chrome.exe") if local else None,
        (Path(relay) / "relay" / "chrome.exe") if relay else None,
        Path(pf86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(pf) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        (Path(local) / "Microsoft" / "Edge" / "Application" / "msedge.exe") if local else None,
        shutil.which("chrome"),
        shutil.which("msedge"),
    ]
    found: list[Path] = []
    seen: set[str] = set()
    for item in cands:
        if not item:
            continue
        try:
            path = Path(item)
            if not path.is_file():
                continue
            key = str(path).lower()
            if key in seen:
                continue
            seen.add(key)
            found.append(path)
        except OSError:
            continue
    return found


def find_browser() -> Optional[Path]:
    browsers = find_browsers()
    return browsers[0] if browsers else None


def _browser_label(exe: Path) -> str:
    name = exe.name.lower()
    if "msedge" in name:
        return "Edge"
    if "chrome" in name:
        return "Chrome"
    return exe.stem


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def default_config() -> dict[str, Any]:
    return {
        "download_dir": str(APP_DIR / "downloads"),
        "quality": "1080",
        "audio_format": "mp3",
        "audio_quality": "192",
        "container": "mp4",
        "write_subtitles": False,
        "auto_subtitles": False,
        "embed_subtitles": False,
        "subtitle_langs": "zh-Hans,zh-CN,zh-TW,zh,en",
        "write_thumbnail": False,
        "embed_thumbnail": False,
        "write_metadata": True,
        "download_playlist": False,
        "concurrent": 1,
        "sleep_interval": 1.5,
        "retries": 5,
        "speed_limit_kb": 0,
        "proxy": "",
        "use_cookies": True,
        "auto_sync_cookies": True,
        "cookies_file": str(DATA_DIR / "cookies.txt"),
        "browser_profile": str(DATA_DIR / "browser-profile"),
        "browser_port": 9333,
        "use_js_runtimes": True,
        "use_pot": True,
        "pot_url": "http://127.0.0.1:4416",
        "clipboard_watch": False,
        "auto_start": True,
    }


class Config:
    def __init__(self, path: Path | None = None):
        self.path = path or (DATA_DIR / "config.json")
        self._lock = threading.RLock()
        self.data = default_config()
        self.load()

    def load(self) -> None:
        try:
            if self.path.exists():
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    for k, v in loaded.items():
                        if k in self.data:
                            self.data[k] = v
        except Exception as exc:  # broken config should never block start-up
            log_line(f"读取配置失败，使用默认配置: {exc}")

    def save(self) -> None:
        with self._lock:
            try:
                atomic_write_json(self.path, self.data)
            except OSError as exc:
                log_line(f"保存配置失败: {exc}")

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self.data.get(key, default)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self.data)

    def update(self, values: dict[str, Any], save: bool = True) -> None:
        with self._lock:
            for k, v in values.items():
                if k in self.data:
                    self.data[k] = v
        if save:
            self.save()


# ---------------------------------------------------------------------------
# URL / display helpers
# ---------------------------------------------------------------------------

URL_RE = re.compile(r"https?://[^\s<>\"'\]\)]+", re.IGNORECASE)


def extract_urls(text: str) -> list[str]:
    found: list[str] = []
    for line in (text or "").splitlines():
        for m in URL_RE.findall(line):
            u = m.rstrip(".,;，。；)]}>")
            if u and u not in found:
                found.append(u)
    if not found:
        stripped = (text or "").strip()
        if stripped and not any(ch.isspace() for ch in stripped):
            if stripped.startswith("www."):
                stripped = "https://" + stripped
            if URL_RE.match(stripped):
                return [stripped]
    return found


def looks_like_playlist(url: str) -> bool:
    low = (url or "").lower()
    return any(
        token in low
        for token in ("/playlist", "list=", "/channel/", "/videos", "/shorts?", "start_radio=")
    ) or ("youtube.com/@" in low and "/watch" not in low)


def youtube_video_id(url: str) -> str:
    try:
        p = urlparse(url)
    except Exception:
        return ""
    if "youtu.be" in p.netloc:
        return p.path.strip("/").split("/")[0]
    if "youtube.com" in p.netloc:
        if p.path == "/watch":
            for part in p.query.split("&"):
                if part.startswith("v="):
                    return part[2:]
        segs = [s for s in p.path.split("/") if s]
        if len(segs) >= 2 and segs[0] in ("shorts", "embed", "live", "v"):
            return segs[1]
    return ""


def format_duration(seconds: float | int | None) -> str:
    try:
        seconds = int(float(seconds or 0))
    except (TypeError, ValueError):
        return ""
    if seconds <= 0:
        return ""
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_bytes(n: float | int | None) -> str:
    try:
        n = float(n or 0)
    except (TypeError, ValueError):
        return "0 B"
    if n < 1024:
        return f"{int(n)} B"
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024.0
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}"
    return f"{n:.1f} TB"


def format_speed(n: float | None) -> str:
    if not n:
        return ""
    return f"{format_bytes(n)}/s"


QUALITY_CHOICES: list[tuple[str, str]] = [
    ("best", "最佳画质（自动）"),
    ("2160", "4K · 2160p"),
    ("1440", "2K · 1440p"),
    ("1080", "1080p · 全高清（推荐）"),
    ("720", "720p · 高清"),
    ("480", "480p"),
    ("360", "360p"),
    ("audio", "仅音频（MP3 / M4A 等）"),
]
QUALITY_LABELS = dict(QUALITY_CHOICES)
QUALITY_LABELS["4320"] = "8K · 4320p"
AUDIO_FORMATS = [("mp3", "MP3"), ("m4a", "M4A (AAC)"), ("flac", "FLAC 无损"), ("wav", "WAV 无损"), ("opus", "Opus")]
AUDIO_FORMAT_LABELS = dict(AUDIO_FORMATS)
CONTAINER_CHOICES = [("auto", "自动（保持原始封装）"), ("mp4", "MP4（兼容性最好）"), ("mkv", "MKV（无损封装）")]
CONTAINER_LABELS = dict(CONTAINER_CHOICES)
AUDIO_BITRATES = [("128", "128 kbps"), ("192", "192 kbps (推荐)"), ("256", "256 kbps"), ("320", "320 kbps")]
AUDIO_BITRATE_LABELS = dict(AUDIO_BITRATES)

STATUS_TEXT = {
    "queued": "等待中",
    "parsing": "解析中",
    "ready": "待下载",
    "downloading": "下载中",
    "pausing": "正在暂停…",
    "paused": "已暂停",
    "completed": "已完成",
    "error": "失败",
    "cancelled": "已取消",
}


# ---------------------------------------------------------------------------
# Cookie helpers
# ---------------------------------------------------------------------------

AUTH_COOKIE_NAMES = {
    "SID", "HSID", "SSID", "APISID", "SAPISID", "LOGIN_INFO",
    "__Secure-1PSID", "__Secure-3PSID", "__Secure-1PAPISID", "__Secure-3PAPISID",
    "__Secure-1PSIDTS", "__Secure-3PSIDTS", "VISITOR_INFO1_LIVE", "VISITOR_PRIVACY_METADATA",
}


def inspect_cookies(path: Path | str | None) -> dict[str, Any]:
    p = Path(path) if path else None
    info: dict[str, Any] = {
        "path": str(p) if p else "",
        "exists": bool(p and p.is_file()),
        "total": 0,
        "youtube": 0,
        "auth": 0,
        "has_login": False,
        "mtime": 0.0,
        "auth_names": [],
    }
    if not p or not p.is_file():
        return info
    try:
        info["mtime"] = p.stat().st_mtime
        auth_names: set[str] = set()
        with open(p, "r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip("\r\n")
                if not line:
                    continue
                if line.startswith("#HttpOnly_"):
                    line = line[len("#HttpOnly_"):]
                elif line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) < 7:
                    continue
                info["total"] += 1
                domain = parts[0].lower()
                name = parts[5]
                if "youtube.com" in domain or "google.com" in domain or "googlevideo.com" in domain:
                    info["youtube"] += 1
                if name in AUTH_COOKIE_NAMES:
                    auth_names.add(name)
                if name == "LOGIN_INFO":
                    info["has_login"] = True
        info["auth_names"] = sorted(auth_names)
        info["auth"] = len(auth_names)
    except OSError as exc:
        info["error"] = str(exc)
    return info


def copy_cookies_file(src: Path | str, dst: Path | str) -> dict[str, Any]:
    src_p, dst_p = Path(src), Path(dst)
    text = src_p.read_text(encoding="utf-8-sig", errors="replace")
    if not text.strip():
        raise ValueError("Cookie 文件为空")
    lines = [ln for ln in text.splitlines()
             if ln.strip() and (ln.startswith("#HttpOnly_") or not ln.startswith("#"))]
    valid = 0
    for ln in lines:
        if len(ln.split("\t")) >= 7:
            valid += 1
    if valid == 0:
        raise ValueError("不是有效的 Netscape cookies.txt 格式（应为制表符分隔的 7 列）")
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    header = "# Netscape HTTP Cookie File\n"
    if text.lstrip("\ufeff").startswith("# Netscape HTTP Cookie File"):
        content = text.lstrip("\ufeff")
    else:
        content = header + text
    dst_p.write_text(content, encoding="utf-8")
    return inspect_cookies(dst_p)


# ---------------------------------------------------------------------------
# Browser login / CDP cookie export
# ---------------------------------------------------------------------------

def _cdp_ready(port: int) -> bool:
    import http.client
    conn = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=1.5)
        conn.request("GET", "/json/version")
        resp = conn.getresponse()
        resp.read(65536)
        return resp.status == 200
    except Exception:
        return False
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def read_browser_session() -> dict[str, Any]:
    try:
        if SESSION_FILE.exists():
            data = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def stop_browser_session() -> None:
    """Try to close the app-managed debug browser via CDP (best effort)."""
    session = read_browser_session()
    port = session.get("port")
    if port and _cdp_ready(int(port)):
        try:
            import http.client
            conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=1.5)
            conn.request("GET", "/json/version")
            resp = conn.getresponse()
            version = json.loads(resp.read(65536).decode("utf-8"))
            conn.close()
            ws_url = version.get("webSocketDebuggerUrl", "")
            if ws_url:
                # No third-party websocket module is guaranteed; leave the browser running.
                pass
        except Exception:
            pass


def _stop_browser_process(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=4)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=2)
        except Exception:
            pass


def _find_free_cdp_port(start: int) -> int:
    for p in range(int(start), int(start) + 30):
        if not _port_in_use(p):
            return p
    return int(start)


def _probe_browser_page(port: int, timeout: float = 10.0) -> tuple[bool, str]:
    """Verify that the browser can actually render a page through CDP."""
    node = find_node()
    script = TOOLS_DIR / "cdp_probe.mjs"
    if not node or not script.exists():
        # Node is bundled with the app; if it is unexpectedly missing, fall
        # back to the CDP port check so the browser can still be opened.
        return True, ""
    try:
        cp = subprocess.run(
            [str(node), str(script), str(int(port)), str(int(timeout * 1000))],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout + 5, creationflags=CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return False, "检测浏览器页面超时"
    except OSError as exc:
        return False, f"运行浏览器检测助手失败: {exc}"
    for line in reversed((cp.stdout or "").splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if payload.get("ok"):
            return True, ""
        return False, str(payload.get("error") or "浏览器页面不可用")
    detail = (cp.stderr or cp.stdout or "").strip()
    try:
        for line in reversed(detail.splitlines()):
            line = line.strip()
            if line.startswith("{"):
                payload = json.loads(line)
                if payload.get("error"):
                    detail = str(payload["error"])
                    break
    except Exception:
        pass
    return False, detail[-300:] or f"页面检测退出码 {cp.returncode}"


def launch_login_browser(config: Config, force_new: bool = False) -> tuple[int, Optional[subprocess.Popen], str]:
    """Launch Chrome/Edge with an app-owned profile and remote debugging.

    Returns (port, process-or-None, message).  If a debug browser is already
    running on the saved port it is reused.
    """
    session = read_browser_session()
    saved_port = int(session.get("port") or config.get("browser_port") or 9333)
    if not force_new and _cdp_ready(saved_port):
        healthy, detail = _probe_browser_page(saved_port)
        if healthy:
            return saved_port, None, "已连接到登录浏览器"
        log_line(f"已保存的登录浏览器页面无响应，重新启动: {detail}")
    browsers = find_browsers()
    if not browsers:
        raise RuntimeError("没有找到 Chrome 或 Edge，请先安装其中任一浏览器。")
    profile = Path(config.get("browser_profile") or (DATA_DIR / "browser-profile"))
    profile.mkdir(parents=True, exist_ok=True)
    failures: list[str] = []
    for exe in browsers:
        label = _browser_label(exe)
        for compat in (False, True):
            port = _find_free_cdp_port(saved_port + len(failures))
            variant = f"{label} 兼容模式" if compat else label
            args = [
                str(exe),
                f"--user-data-dir={profile}",
                f"--remote-debugging-port={port}",
                "--remote-allow-origins=*",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-popup-blocking",
                "--new-window",
            ]
            if compat:
                # In some sandboxed launch contexts Chromium starts and then
                # immediately exits (Chrome) or cannot spawn renderers (Edge).
                # Turning off the browser sandbox lets the dedicated, app-owned
                # login profile render normally. It is only used as a fallback.
                args.append("--no-sandbox")
            args.append("https://www.youtube.com/")
            log_line(f"启动登录浏览器: {exe} port={port} profile={profile} compat={compat}")
            try:
                # No DETACHED flags: browsers are GUI processes and stay alive
                # on their own, while inheriting fewer quirks from the launcher.
                proc = subprocess.Popen(
                    args,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    close_fds=True,
                )
            except OSError as exc:
                failures.append(f"{variant} 无法启动：{exc}")
                log_line(f"{variant} 无法启动: {exc}")
                continue

            # Wait for CDP. Then verify the renderer is really alive: Edge can
            # expose CDP while every page stays blank after its renderer crashes.
            deadline = time.time() + 25
            while time.time() < deadline:
                if _cdp_ready(port):
                    break
                if proc.poll() is not None:
                    break
                time.sleep(0.4)

            if _cdp_ready(port):
                healthy, probe_detail = _probe_browser_page(port)
                if healthy:
                    try:
                        atomic_write_json(SESSION_FILE, {
                            "port": port, "browser": str(exe), "profile": str(profile),
                            "started_at": time.time(), "pid": proc.pid, "compat": compat,
                        })
                    except OSError as exc:
                        log_line(f"保存浏览器会话失败: {exc}")
                    config.update({"browser_port": port})
                    if failures:
                        message = f"{'；'.join(failures)}；已自动改用 {variant} 打开登录浏览器"
                    else:
                        message = "登录浏览器已打开"
                    if compat:
                        message += "（兼容模式已关闭浏览器沙盒，请仅用于登录 YouTube，登录后关闭该窗口）"
                    return port, proc, message
                failures.append(f"{variant} 页面无响应")
                log_line(f"{variant} 页面无响应: {probe_detail}")
                _stop_browser_process(proc)
                time.sleep(0.8)
                continue

            if proc.poll() is not None:
                code = proc.returncode
                failures.append(f"{variant} 启动后立即退出（代码 {hex(code & 0xFFFFFFFF)}）")
                log_line(f"{variant} 启动后立即退出，退出码 {code}")
            else:
                failures.append(f"{variant} 调试端口 {port} 未就绪")
                log_line(f"{variant} 启动超时，CDP 端口仍未就绪")
                _stop_browser_process(proc)
            # Give the failed browser a moment to release the profile directory.
            time.sleep(0.8)

    raise RuntimeError(
        "登录浏览器启动失败：" + "；".join(failures) +
        "。\n请关闭所有占用该配置目录的浏览器窗口后重试，或直接导入 cookies.txt。"
    )


def _port_in_use(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=0.6):
            return True
    except OSError:
        return False


def export_cookies_via_cdp(port: int, out_path: Path | str) -> tuple[bool, dict[str, Any]]:
    node = find_node()
    script = TOOLS_DIR / "cdp_cookies.mjs"
    if not node:
        return False, {"error": "未找到 Node.js，无法导出登录会话"}
    if not script.exists():
        return False, {"error": f"缺少 CDP 助手脚本: {script}"}
    try:
        cp = subprocess.run(
            [str(node), str(script), str(int(port)), str(out_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, creationflags=CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return False, {"error": "导出 Cookie 超时（浏览器可能已关闭）"}
    except OSError as exc:
        return False, {"error": f"运行 CDP 助手失败: {exc}"}
    payload: dict[str, Any] = {}
    for line in reversed((cp.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                payload = json.loads(line)
                break
            except json.JSONDecodeError:
                continue
    if cp.returncode != 0 or not payload.get("ok"):
        err = payload.get("error") or (cp.stderr or "").strip() or f"退出码 {cp.returncode}"
        return False, {"error": str(err)[-800:]}
    status = inspect_cookies(out_path)
    payload["status"] = status
    return True, payload


def ensure_session_export(config: Config, force: bool = True, min_age: float = 300.0) -> tuple[bool, str]:
    session = read_browser_session()
    port = int(session.get("port") or config.get("browser_port") or 0)
    if not port or not _cdp_ready(port):
        return False, "登录浏览器未在运行或调试端口不可用"
    out = Path(config.get("cookies_file") or (DATA_DIR / "cookies.txt"))
    if out.exists() and not force:
        try:
            if time.time() - out.stat().st_mtime < min_age:
                return True, "Cookie 仍然新鲜"
        except OSError:
            pass
    ok, payload = export_cookies_via_cdp(port, out)
    if not ok:
        return False, str(payload.get("error") or "导出失败")
    config.update({"use_cookies": True, "cookies_file": str(out)})
    status = payload.get("status") or inspect_cookies(out)
    return True, f"已导出 {status.get('youtube', 0)} 个 YouTube/Google Cookie（登录态：{'已登录' if status.get('has_login') else '未检测到登录'}）"


_AUTO_SYNC_LOCK = threading.Lock()
_LAST_AUTO_SYNC = 0.0


def maybe_auto_sync_cookies(config: Config) -> None:
    """Refresh app-managed browser cookies before a download (throttled)."""
    global _LAST_AUTO_SYNC
    if not config.get("auto_sync_cookies", True):
        return
    if time.time() - _LAST_AUTO_SYNC < 300:
        return
    with _AUTO_SYNC_LOCK:
        if time.time() - _LAST_AUTO_SYNC < 300:
            return
        session = read_browser_session()
        port = int(session.get("port") or 0)
        try:
            if port and _cdp_ready(port):
                ok, msg = ensure_session_export(config, force=False, min_age=300)
                log_line(f"自动同步登录 Cookie: {ok} {msg}")
            _LAST_AUTO_SYNC = time.time()
        except Exception as exc:
            log_line(f"自动同步登录 Cookie 异常: {exc}")
            _LAST_AUTO_SYNC = time.time()


# ---------------------------------------------------------------------------
# Thumbnail helper (uses ffmpeg so Tk's built-in PNG loader can display it)
# ---------------------------------------------------------------------------

def download_thumbnail_png(url: str, video_id: str, config: Config) -> Optional[Path]:
    if not url:
        return None
    safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", video_id or str(abs(hash(url))))[:80]
    out_png = THUMBS_DIR / f"{safe_id}.png"
    if out_png.exists() and out_png.stat().st_size > 0:
        return out_png
    src = THUMBS_DIR / f"{safe_id}.src"
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return None
    try:
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        proxy = (config.get("proxy") or "").strip()
        if proxy and proxy != "direct":
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
            data = opener.open(req, timeout=15).read()
        else:
            data = urllib.request.urlopen(req, timeout=15).read()
        if not data:
            return None
        src.write_bytes(data)
        cp = subprocess.run(
            [str(ffmpeg), "-y", "-loglevel", "error", "-i", str(src),
             "-vf", "scale=320:180:force_original_aspect_ratio=increase,crop=320:180",
             "-frames:v", "1", str(out_png)],
            capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW,
        )
        if cp.returncode == 0 and out_png.exists() and out_png.stat().st_size > 0:
            return out_png
    except Exception as exc:
        log_line(f"下载缩略图失败 {video_id}: {exc}")
    finally:
        try:
            if src.exists():
                src.unlink()
        except OSError:
            pass
    return None


# ---------------------------------------------------------------------------
# yt-dlp integration
# ---------------------------------------------------------------------------

try:
    import yt_dlp
    from yt_dlp import YoutubeDL
    YTDLP_AVAILABLE = True
    YTDLP_VERSION = getattr(yt_dlp.version, "__version__", "unknown")
except Exception as _exc:  # pragma: no cover - shown in UI if runtime is broken
    yt_dlp = None  # type: ignore[assignment]
    YoutubeDL = None  # type: ignore[assignment]
    YTDLP_AVAILABLE = False
    YTDLP_VERSION = ""
    _YTDLP_IMPORT_ERROR = _exc
else:
    _YTDLP_IMPORT_ERROR = None


def friendly_error(raw: str, config: Config | None = None) -> str:
    low = (raw or "").lower()
    if any(k in low for k in ("sign in to confirm", "not a bot", "confirm you’re not a bot", "confirm you're not a bot")):
        return ("YouTube 触发了人机验证。\n"
                "请到「设置 → 登录与反机器人」：打开登录浏览器并登录 YouTube 后点击「保存登录会话」，"
                "或手动导入 cookies.txt；同时确认 PO Token 服务状态为“运行中”。")
    if "failed to decrypt" in low or "dpapi" in low or "could not find" in low and "cookie" in low:
        return ("无法读取浏览器 Cookie（新版 Chrome 的加密方式不受支持）。\n"
                "请不要使用 yt-dlp 的“从浏览器读取”；改用本应用的登录浏览器保存会话，或导入 cookies.txt。")
    if "private video" in low or "this video is private" in low:
        return "这是私享视频，需要登录有权限的账号后才能下载。"
    if "members-only" in low or "join this channel" in low:
        return "这是会员专属视频，需要已加入频道的账号 Cookie。"
    if "age" in low and ("restrict" in low or "confirm" in low or "sign in" in low):
        return "视频有年龄限制，需要登录账号 Cookie 才能下载。"
    if "requested format is not available" in low:
        return "所选画质/格式不可用，请换一个画质或输出格式后重试。"
    if "video unavailable" in low or "this video is not available" in low or "has been removed" in low:
        return "视频不可用、已删除，或当前地区/网络无法访问。"
    if "unsupported url" in low:
        return "不支持的链接。请确认粘贴的是视频页面地址（不是频道首页或搜索页）。"
    if "http error 429" in low or "too many requests" in low:
        return "请求过于频繁（429）。请稍后再试，并把同时下载数设为 1、请求间隔调大。"
    if "http error 403" in low or "forbidden" in low:
        return ("服务器拒绝访问（403）。可能是 Cookie/PO Token 失效或网络节点被限制：\n"
                "刷新登录会话，或稍后重试。")
    if "unable to download webpage" in low or "timed out" in low or "connection" in low or "ssl" in low or "getaddrinfo" in low:
        return "网络连接失败或超时。请检查网络/代理设置后重试。"
    if "ffmpeg" in low and ("not found" in low or "not installed" in low or "not found" in low):
        return "缺少 ffmpeg，无法合并音视频或转换格式。请确认程序目录的 runtime\\ffmpeg 存在。"
    if "ffmpeg exited with code" in low or "postprocessing" in low:
        return "ffmpeg 后处理失败。可尝试把输出格式改为自动或 MKV 后重试。"
    if "no video formats found" in low:
        return "没有找到可下载的视频格式。请检查链接，或刷新登录会话。"
    if "geo" in low and "block" in low:
        return "该视频有地区限制，当前网络无法下载。"
    if "this live event will begin" in low:
        return "直播尚未开始，暂时无法下载。"
    first = next((ln.strip() for ln in (raw or "").splitlines() if ln.strip()), "")
    clean = re.sub(r"\x1b\[[0-9;]*m", "", first)
    if clean.startswith("ERROR:"):
        clean = clean[6:].strip()
    return ("下载失败：" + (clean[:300] if clean else "未知错误"))


def build_format_selector(task: "Task") -> str:
    q = str(task.quality or "1080")
    if task.is_audio or q == "audio":
        return "bestaudio[ext=m4a]/bestaudio/best"
    container = task.container or "mp4"
    if q == "best":
        if container == "mp4":
            return "bestvideo+bestaudio[ext=m4a]/bestvideo+bestaudio/best"
        return "bestvideo+bestaudio/best"
    try:
        h = int(q)
    except ValueError:
        h = 1080
    if h <= 1080:
        return (f"bestvideo[height<={h}][vcodec^=avc1]+bestaudio[ext=m4a]/"
                f"bestvideo[height<={h}]+bestaudio[ext=m4a]/"
                f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best")
    return (f"bestvideo[height<={h}]+bestaudio[ext=m4a]/"
            f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best")


def _apply_proxy(opts: dict[str, Any], config: dict[str, Any]) -> None:
    proxy = str(config.get("proxy") or "").strip()
    if proxy.lower() in ("direct", "none", "off", "直连"):
        opts["proxy"] = ""  # yt-dlp treats empty string as no proxy
    elif proxy:
        opts["proxy"] = proxy


def _apply_common_options(opts: dict[str, Any], config: dict[str, Any],
                          logger_obj: Any = None, for_metadata: bool = False) -> None:
    opts.update({
        "quiet": True,
        "no_warnings": False,
        "noprogress": True,
        "windowsfilenames": True,
        "noplaylist": True,
        "cachedir": str(CACHE_DIR),
        "socket_timeout": 25,
        "retries": max(0, int(config.get("retries") or 5)),
        "fragment_retries": max(0, int(config.get("retries") or 5)),
        "extractor_retries": 2,
        "sleep_interval_requests": max(0.0, float(config.get("sleep_interval") or 0)),
        "color": "no_color",
    })
    if logger_obj is not None:
        opts["logger"] = logger_obj
    node = find_node()
    if config.get("use_js_runtimes", True) and node:
        opts["js_runtimes"] = {"node": {"path": str(node)}}
    elif config.get("use_js_runtimes", True):
        deno = shutil.which("deno")
        if deno:
            opts["js_runtimes"] = {"deno": {"path": deno}}
    if config.get("use_pot", True):
        base_url = str(config.get("pot_url") or "http://127.0.0.1:4416").rstrip("/")
        opts["extractor_args"] = {
            "youtubepot-bgutilhttp": {"base_url": [base_url]},
        }
    _apply_proxy(opts, config)
    cookies = Path(config.get("cookies_file") or (DATA_DIR / "cookies.txt"))
    if config.get("use_cookies", True) and cookies.is_file() and cookies.stat().st_size > 0:
        cinfo = inspect_cookies(cookies)
        if cinfo.get("total", 0) > 0:
            opts["cookiefile"] = str(cookies)
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        opts["ffmpeg_location"] = str(ffmpeg)


def build_download_options(task: "Task", config: dict[str, Any], logger_obj: Any,
                           progress_hook: Callable, pp_hook: Callable,
                           match_filter: Callable) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "paths": {"home": str(Path(config.get("download_dir") or (APP_DIR / "downloads")))},
        "outtmpl": {"default": "%(title).200B [%(id)s].%(ext)s"},
        "continuedl": True,
        "format": build_format_selector(task),
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [pp_hook],
        "match_filter": match_filter,
        "ignoreerrors": False,
    }
    _apply_common_options(opts, config, logger_obj)
    sleep_gap = float(config.get("sleep_interval") or 0)
    if sleep_gap > 0:
        opts["sleep_interval"] = sleep_gap
        opts["max_sleep_interval"] = sleep_gap + 1.0
    limit_kb = int(config.get("speed_limit_kb") or 0)
    if limit_kb > 0:
        opts["ratelimit"] = limit_kb * 1024

    is_audio = task.is_audio or task.quality == "audio"
    postprocessors: list[dict[str, Any]] = []
    if is_audio:
        fmt = task.audio_format or "mp3"
        bitrate = str(config.get("audio_quality") or "192")
        postprocessors.append({
            "key": "FFmpegExtractAudio",
            "preferredcodec": fmt,
            "preferredquality": bitrate if fmt in ("mp3", "m4a", "opus") else "0",
        })
    if config.get("write_metadata", True):
        postprocessors.append({"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": True})
    # subtitles
    want_sub = bool(config.get("write_subtitles") or config.get("auto_subtitles"))
    embed_sub = bool(config.get("embed_subtitles")) and want_sub and not is_audio
    if want_sub:
        opts["writesubtitles"] = bool(config.get("write_subtitles", True))
        opts["writeautomaticsub"] = bool(config.get("auto_subtitles", True))
        langs = [s.strip() for s in str(config.get("subtitle_langs") or "zh-Hans,zh-CN,zh-TW,zh,en").split(",") if s.strip()]
        opts["subtitleslangs"] = langs or ["zh-Hans", "zh", "en"]
        opts["subtitlesformat"] = "srt/best"
    # thumbnails
    want_thumb_file = bool(config.get("write_thumbnail"))
    embed_thumb = bool(config.get("embed_thumbnail"))
    if want_thumb_file or embed_thumb:
        opts["writethumbnail"] = True
    if embed_thumb:
        postprocessors.append({"key": "EmbedThumbnail"})
    if embed_sub:
        postprocessors.append({"key": "EmbedSubtitle"})
    if postprocessors:
        opts["postprocessors"] = postprocessors
    container = (task.container or "auto").lower()
    if not is_audio and container in ("mp4", "mkv"):
        opts["merge_output_format"] = container
    return opts


def build_metadata_options(config: dict[str, Any], playlist: bool, flat: bool,
                           logger_obj: Any = None) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "skip_download": True,
        "noplaylist": not playlist,
        "ignoreerrors": False,
    }
    if playlist:
        opts["extract_flat"] = "in_playlist" if flat else False
    _apply_common_options(opts, config, logger_obj, for_metadata=True)
    return opts


class _CollectLogger:
    def __init__(self, sink: Callable[[str], None]):
        self._sink = sink
    def debug(self, msg: str) -> None:
        if msg and not msg.startswith("[debug]"):
            self._sink(msg)
    def warning(self, msg: str) -> None:
        self._sink(msg)
    def error(self, msg: str) -> None:
        self._sink(msg)


def summarize_info(info: dict[str, Any]) -> dict[str, Any]:
    entries_raw = info.get("entries")
    entries: list[dict[str, Any]] = []
    if entries_raw is not None:
        try:
            for e in entries_raw:
                if not e:
                    continue
                url = e.get("webpage_url") or e.get("url") or ""
                if not (isinstance(url, str) and url.startswith("http")):
                    vid = e.get("id")
                    if vid:
                        url = f"https://www.youtube.com/watch?v={vid}"
                if not url:
                    continue
                entries.append({
                    "url": url,
                    "title": e.get("title") or "未命名视频",
                    "id": e.get("id") or "",
                    "duration": e.get("duration") or 0,
                    "uploader": e.get("uploader") or e.get("channel") or info.get("uploader") or info.get("channel") or "",
                })
        except TypeError:
            pass
    is_playlist = info.get("_type") in ("playlist", "multi_video") or bool(entries)
    thumbnail = info.get("thumbnail") or ""
    if not thumbnail:
        thumbs = info.get("thumbnails") or []
        if thumbs:
            thumbnail = thumbs[-1].get("url") or ""
    return {
        "is_playlist": is_playlist,
        "title": info.get("title") or ("播放列表" if is_playlist else "未命名视频"),
        "uploader": info.get("uploader") or info.get("channel") or "",
        "duration": info.get("duration") or 0,
        "thumbnail": thumbnail,
        "id": info.get("id") or "",
        "url": info.get("webpage_url") or info.get("original_url") or "",
        "entries": entries,
        "count": len(entries),
    }


def parse_url_info(url: str, config: Config, playlist: bool, flat: bool) -> dict[str, Any]:
    """Fetch metadata only.  Raises RuntimeError with the original error text."""
    if not YTDLP_AVAILABLE:
        raise RuntimeError(f"yt-dlp 运行时不可用: {_YTDLP_IMPORT_ERROR}")
    cfg = config.snapshot()
    logs: deque[str] = deque(maxlen=80)
    logger = _CollectLogger(lambda m: logs.append(m))
    opts = build_metadata_options(cfg, playlist=playlist, flat=flat, logger_obj=logger)
    try:
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        if not isinstance(info, dict):
            raise RuntimeError("没有获取到视频信息")
        if info.get("_type") == "playlist" and not info.get("entries"):
            # empty playlist / channel with no entries
            pass
        return info
    except Exception as exc:
        raw = str(exc)
        if logs:
            raw = raw + "\n" + "\n".join(list(logs)[-12:])
        raise RuntimeError(raw) from exc


def probe_tools(config: Config) -> dict[str, Any]:
    node = find_node()
    ffmpeg = find_ffmpeg()
    session = read_browser_session()
    port = int(session.get("port") or 0)
    return {
        "yt_dlp": YTDLP_AVAILABLE,
        "yt_dlp_version": YTDLP_VERSION,
        "yt_dlp_error": str(_YTDLP_IMPORT_ERROR) if _YTDLP_IMPORT_ERROR else "",
        "node": str(node) if node else "",
        "ffmpeg": str(ffmpeg) if ffmpeg else "",
        "ffprobe": str(find_ffprobe() or ""),
        "browser": str(find_browser() or ""),
        "browser_running": bool(port and _cdp_ready(port)),
        "browser_port": port,
        "cookies": inspect_cookies(config.get("cookies_file")),
    }


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------

@dataclass
class Task:
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    url: str = ""
    title: str = "正在获取视频信息…"
    uploader: str = ""
    duration: float = 0.0
    thumbnail: str = ""
    quality: str = "1080"
    is_audio: bool = False
    audio_format: str = "mp3"
    container: str = "mp4"
    status: str = "queued"
    phase: str = ""
    progress: float = 0.0
    speed: float = 0.0
    eta: Optional[float] = None
    downloaded: float = 0.0
    total: float = 0.0
    filename: str = ""
    error: str = ""
    error_raw: str = ""
    created_at: float = field(default_factory=time.time)
    completed_at: float = 0.0
    file_size: float = 0.0
    video_id: str = ""
    log_tail: list[str] = field(default_factory=list)
    playlist_title: str = ""

    def quality_label(self) -> str:
        if self.is_audio or self.quality == "audio":
            return f"音频 · {(self.audio_format or 'mp3').upper()}"
        base = QUALITY_LABELS.get(str(self.quality), f"{self.quality}p")
        cont = (self.container or "auto").upper()
        return f"{base} · {cont if cont != 'AUTO' else '自动封装'}"

    def status_label(self) -> str:
        base = STATUS_TEXT.get(self.status, self.status)
        if self.status == "downloading" and self.phase and self.phase != base:
            return f"{base} · {self.phase}"
        return base

    def to_history(self) -> dict[str, Any]:
        return {
            "id": self.id, "url": self.url, "title": self.title, "uploader": self.uploader,
            "duration": self.duration, "thumbnail": self.thumbnail, "quality": self.quality,
            "is_audio": self.is_audio, "audio_format": self.audio_format,
            "container": self.container, "filename": self.filename,
            "file_size": self.file_size, "completed_at": self.completed_at,
            "video_id": self.video_id, "log_tail": self.log_tail[-10:],
        }

    @classmethod
    def from_history(cls, d: dict[str, Any]) -> "Task":
        t = cls(
            id=str(d.get("id") or uuid.uuid4().hex[:12]), url=str(d.get("url") or ""),
            title=str(d.get("title") or "未命名视频"), uploader=str(d.get("uploader") or ""),
            duration=float(d.get("duration") or 0), thumbnail=str(d.get("thumbnail") or ""),
            quality=str(d.get("quality") or "1080"), is_audio=bool(d.get("is_audio")),
            audio_format=str(d.get("audio_format") or "mp3"),
            container=str(d.get("container") or "mp4"),
            status="completed", progress=100.0,
            filename=str(d.get("filename") or ""), completed_at=float(d.get("completed_at") or 0),
            file_size=float(d.get("file_size") or 0), video_id=str(d.get("video_id") or ""),
            log_tail=list(d.get("log_tail") or []),
        )
        try:
            if t.filename and Path(t.filename).exists():
                t.file_size = float(Path(t.filename).stat().st_size)
        except OSError:
            pass
        return t


class TaskAborted(Exception):
    pass


class _TaskLogger:
    def __init__(self, task: Task):
        self.task = task
        self._lock = threading.Lock()
    def _add(self, msg: str) -> None:
        msg = re.sub(r"\x1b\[[0-9;]*m", "", str(msg or "").strip())
        if not msg:
            return
        with self._lock:
            self.task.log_tail.append(msg[:600])
            if len(self.task.log_tail) > 60:
                del self.task.log_tail[:-60]
    def debug(self, msg: str) -> None:
        if msg and not msg.startswith("[debug]"):
            self._add(msg)
    def warning(self, msg: str) -> None:
        self._add(msg)
    def error(self, msg: str) -> None:
        self._add(msg)


class DownloadManager:
    def __init__(self, config: Config, events: "queue.Queue[tuple]", history_limit: int = 300):
        self.config = config
        self.events = events
        self.history_limit = history_limit
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self.tasks: dict[str, Task] = {}
        self.active_order: list[str] = []
        self.history_order: list[str] = []
        self._queue: deque[str] = deque()
        self._queued: set[str] = set()
        self._active = 0
        self._cancel_events: dict[str, threading.Event] = {}
        self._pause_requests: set[str] = set()
        self._stop_requests: set[str] = set()
        self._shutdown = False
        self._workers = [threading.Thread(target=self._worker_loop, name=f"tf-worker-{i}", daemon=True)
                         for i in range(4)]
        for w in self._workers:
            w.start()
        self._load_history()

    # ---- persistence -----------------------------------------------------
    def _load_history(self) -> None:
        try:
            if not HISTORY_FILE.exists():
                return
            data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                return
            for d in data[: self.history_limit]:
                if not isinstance(d, dict) or not d.get("url"):
                    continue
                t = Task.from_history(d)
                if t.id in self.tasks:
                    continue
                self.tasks[t.id] = t
                self.history_order.append(t.id)
        except Exception as exc:
            log_line(f"读取历史记录失败: {exc}")

    def save_history(self) -> None:
        with self._lock:
            records = [self.tasks[tid].to_history() for tid in self.history_order
                       if tid in self.tasks and self.tasks[tid].status == "completed"]
        try:
            atomic_write_json(HISTORY_FILE, records[: self.history_limit])
        except OSError as exc:
            log_line(f"保存历史记录失败: {exc}")

    # ---- queries ---------------------------------------------------------
    def active_tasks(self) -> list[Task]:
        with self._lock:
            return [self.tasks[i] for i in self.active_order if i in self.tasks]

    def history_tasks(self) -> list[Task]:
        with self._lock:
            return [self.tasks[i] for i in self.history_order if i in self.tasks]

    def get_task(self, tid: str) -> Optional[Task]:
        return self.tasks.get(tid)

    def has_active_url(self, url: str) -> bool:
        norm = url.strip().rstrip("/")
        with self._lock:
            for tid in self.active_order:
                t = self.tasks.get(tid)
                if t and t.url.strip().rstrip("/") == norm and t.status not in ("completed",):
                    return True
        return False

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for tid in self.active_order
                       if tid in self.tasks and self.tasks[tid].status in ("downloading", "pausing"))

    def queued_count(self) -> int:
        with self._lock:
            return sum(1 for tid in self._queue if tid in self.tasks and self.tasks[tid].status == "queued")

    # ---- task lifecycle --------------------------------------------------
    def add_task(self, url: str, title: str = "", quality: str | None = None,
                 is_audio: bool = False, audio_format: str | None = None,
                 container: str | None = None, uploader: str = "", duration: float = 0,
                 thumbnail: str = "", video_id: str = "", start: bool = False,
                 playlist_title: str = "") -> Optional[Task]:
        if self.has_active_url(url):
            return None
        cfg = self.config.snapshot()
        task = Task(
            url=url, title=title or "正在获取视频信息…", uploader=uploader,
            duration=float(duration or 0), thumbnail=thumbnail,
            quality=quality or cfg.get("quality") or "1080",
            is_audio=bool(is_audio), audio_format=audio_format or cfg.get("audio_format") or "mp3",
            container=container or cfg.get("container") or "mp4",
            video_id=video_id, playlist_title=playlist_title,
            status="queued",
        )
        with self._lock:
            self.tasks[task.id] = task
            self.active_order.append(task.id)
        self.events.put(("task_added", task.id))
        if start:
            self.start_task(task.id, notify=False)
        return task

    def _notify(self, kind: str, tid: str | None = None) -> None:
        self.events.put((kind, tid))

    def start_task(self, tid: str, notify: bool = True) -> None:
        with self._cond:
            task = self.tasks.get(tid)
            if not task or task.status in ("downloading", "pausing", "completed"):
                return
            if task.status == "error":
                task.error = ""
                task.error_raw = ""
                task.progress = 0.0
                task.phase = ""
            task.status = "queued"
            task.phase = ""
            task.speed = 0
            if tid not in self._queued:
                self._queue.append(tid)
                self._queued.add(tid)
            self._cond.notify_all()
        if notify:
            self._notify("task_updated", tid)

    def pause_task(self, tid: str) -> None:
        changed = False
        with self._cond:
            task = self.tasks.get(tid)
            if not task:
                return
            if task.status == "queued":
                task.status = "paused"
                task.phase = ""
                changed = True
            elif task.status == "downloading":
                self._pause_requests.add(tid)
                task.status = "pausing"
                task.phase = "正在暂停…"
                ev = self._cancel_events.get(tid)
                if ev:
                    ev.set()
                changed = True
        if changed:
            self._notify("task_updated", tid)

    def retry_task(self, tid: str) -> None:
        self.start_task(tid)

    def remove_task(self, tid: str) -> None:
        with self._cond:
            task = self.tasks.get(tid)
            if not task:
                return
            was_active = tid in self.active_order
            if task.status in ("downloading", "pausing"):
                self._stop_requests.add(tid)
                self._pause_requests.discard(tid)
                ev = self._cancel_events.get(tid)
                if ev:
                    ev.set()
            if was_active:
                self.tasks.pop(tid, None)
                try:
                    self.active_order.remove(tid)
                except ValueError:
                    pass
            else:
                self.tasks.pop(tid, None)
                try:
                    self.history_order.remove(tid)
                except ValueError:
                    pass
        if not was_active:
            self.save_history()
        self._notify("task_removed", tid)

    def start_all(self) -> None:
        with self._lock:
            ids = [tid for tid in self.active_order
                   if tid in self.tasks and self.tasks[tid].status in ("queued", "paused", "error")]
        for tid in ids:
            self.start_task(tid, notify=False)
        self._notify("tasks_bulk", None)

    def pause_all(self) -> None:
        with self._lock:
            ids = [tid for tid in self.active_order
                   if tid in self.tasks and self.tasks[tid].status in ("queued", "downloading")]
        for tid in ids:
            self.pause_task(tid)

    def clear_history(self) -> None:
        with self._lock:
            for tid in list(self.history_order):
                self.tasks.pop(tid, None)
            self.history_order.clear()
        self.save_history()
        self._notify("history_cleared", None)

    def poke(self) -> None:
        with self._cond:
            self._cond.notify_all()

    def shutdown(self) -> None:
        with self._cond:
            self._shutdown = True
            for tid in list(self._cancel_events):
                self._stop_requests.add(tid)
                self._cancel_events[tid].set()
            self._cond.notify_all()

    # ---- worker loop -----------------------------------------------------
    def _concurrency(self) -> int:
        try:
            return max(1, min(4, int(self.config.get("concurrent") or 1)))
        except (TypeError, ValueError):
            return 1

    def _worker_loop(self) -> None:
        while True:
            with self._cond:
                while True:
                    if self._shutdown:
                        return
                    while self._queue and self._queue[0] not in self.tasks:
                        self._queued.discard(self._queue.popleft())
                    if not self._queue:
                        self._cond.wait(timeout=0.5)
                        continue
                    if self._active >= self._concurrency():
                        self._cond.wait(timeout=0.5)
                        continue
                    tid = self._queue.popleft()
                    self._queued.discard(tid)
                    task = self.tasks.get(tid)
                    if not task or task.status != "queued":
                        continue
                    self._active += 1
                    task.status = "downloading"
                    task.phase = "解析中"
                    task.error = ""
                    task.error_raw = ""
                    task.speed = 0
                    ev = threading.Event()
                    self._cancel_events[tid] = ev
                    self._pause_requests.discard(tid)
                    self._stop_requests.discard(tid)
                    break
            self._notify("task_updated", tid)
            try:
                self._run_task(task, ev)
            except TaskAborted:
                self._handle_abort(task, tid)
            except Exception as exc:
                self._handle_exception(task, tid, exc)
            finally:
                with self._cond:
                    self._active = max(0, self._active - 1)
                    self._cancel_events.pop(tid, None)
                    self._pause_requests.discard(tid)
                    self._stop_requests.discard(tid)
                    self._cond.notify_all()

    def _handle_abort(self, task: Task, tid: str) -> None:
        with self._lock:
            if self.tasks.get(tid) is not task:
                return  # removed by the user
            if tid in self._pause_requests:
                task.status = "paused"
                task.phase = ""
                task.speed = 0
                task.error = ""
            else:
                self.tasks.pop(tid, None)
                try:
                    self.active_order.remove(tid)
                except ValueError:
                    pass
                self.events.put(("task_removed", tid))
                return
        self._notify("task_updated", tid)

    def _handle_exception(self, task: Task, tid: str, exc: Exception) -> None:
        with self._lock:
            if self.tasks.get(tid) is not task:
                return
            ev = self._cancel_events.get(tid)
            if ev and ev.is_set():
                paused = tid in self._pause_requests
                should_remove = tid in self._stop_requests
            else:
                paused = should_remove = False
            raw = str(exc) or "未知错误"
            if not paused and not should_remove and task.log_tail:
                tail = "\n".join(task.log_tail[-8:])
                if tail not in raw:
                    raw = raw + "\n" + tail
            if paused:
                task.status = "paused"
                task.phase = ""
                task.speed = 0
            elif should_remove:
                self.tasks.pop(tid, None)
                try:
                    self.active_order.remove(tid)
                except ValueError:
                    pass
                self.events.put(("task_removed", tid))
                return
            else:
                task.status = "error"
                task.phase = ""
                task.speed = 0
                task.error_raw = re.sub(r"\x1b\[[0-9;]*m", "", raw)[:4000]
                task.error = friendly_error(raw, self.config)
                log_line(f"任务失败 {task.url}: {task.error_raw[:800]}")
        self._notify("task_updated", tid)

    def _sync_cookie_for_task(self, task: Task, cfg: dict[str, Any]) -> None:
        if cfg.get("auto_sync_cookies", True):
            try:
                maybe_auto_sync_cookies(self.config)
            except Exception as exc:
                task.log_tail.append(f"自动同步 Cookie 失败: {exc}")

    def _run_task(self, task: Task, cancel_event: threading.Event) -> None:
        if not YTDLP_AVAILABLE:
            raise RuntimeError(f"yt-dlp 运行时不可用: {_YTDLP_IMPORT_ERROR}")
        cfg = self.config.snapshot()
        task_dir = Path(cfg.get("download_dir") or (APP_DIR / "downloads"))
        task_dir.mkdir(parents=True, exist_ok=True)
        self._sync_cookie_for_task(task, cfg)
        # Refresh the snapshot if cookie export updated cookie settings.
        cfg = self.config.snapshot()
        started_at = time.time()
        final_state = {"filepath": ""}
        last_error = {"msg": ""}
        task_logger = _TaskLogger(task)

        def capture_info(info: dict[str, Any], *, incomplete: bool = False) -> None:
            if not isinstance(info, dict):
                return
            title = info.get("title")
            if title:
                task.title = str(title)
            uploader = info.get("uploader") or info.get("channel")
            if uploader:
                task.uploader = str(uploader)
            if info.get("duration"):
                try:
                    task.duration = float(info.get("duration") or 0)
                except (TypeError, ValueError):
                    pass
            thumb = info.get("thumbnail")
            if thumb:
                task.thumbnail = str(thumb)
            vid = info.get("id")
            if vid:
                task.video_id = str(vid)
            return None

        def progress_hook(d: dict[str, Any]) -> None:
            if cancel_event.is_set():
                raise TaskAborted()
            info = d.get("info_dict") or {}
            capture_info(info)
            status = d.get("status")
            if status == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                downloaded = d.get("downloaded_bytes") or 0
                if total:
                    pct = min(99.0, max(0.0, downloaded / float(total) * 100.0))
                    task.progress = max(task.progress, pct) if task.progress < 99 else task.progress
                else:
                    frag_i = d.get("fragment_index") or 0
                    frag_n = d.get("fragment_count") or 0
                    if frag_n:
                        task.progress = max(task.progress, min(99.0, frag_i / float(frag_n) * 100.0))
                task.phase = "下载中"
                task.downloaded = float(downloaded or 0)
                task.total = float(total or 0)
                task.speed = float(d.get("speed") or 0)
                task.eta = d.get("eta")
                fn = d.get("filename") or d.get("tmpfilename") or ""
                if fn:
                    task.filename = str(fn)
            elif status == "finished":
                task.progress = max(task.progress, 99.5)
                task.phase = "正在处理"
                task.speed = 0
                try:
                    task.total = float(d.get("total_bytes") or d.get("total_bytes_estimate") or task.total or 0)
                    task.downloaded = task.total or task.downloaded
                except (TypeError, ValueError):
                    pass
                fn = d.get("filename") or ""
                if fn:
                    task.filename = str(fn)

        def pp_hook(d: dict[str, Any]) -> None:
            if cancel_event.is_set():
                raise TaskAborted()
            info = d.get("info_dict") or {}
            capture_info(info)
            status = d.get("status")
            pp = d.get("postprocessor") or ""
            if status == "started":
                task.progress = max(task.progress, 99.5)
                task.phase = f"{pp} 处理中" if pp else "正在处理"
            elif status == "finished":
                fp = info.get("filepath") or ""
                if fp:
                    final_state["filepath"] = str(fp)
                    task.filename = str(fp)

        log_line(f"开始下载: {task.url} quality={task.quality} container={task.container} audio={task.is_audio}")

        def run_extract(local_cfg: dict[str, Any]) -> Any:
            local_opts = build_download_options(task, local_cfg, task_logger, progress_hook, pp_hook, capture_info)
            with YoutubeDL(local_opts) as ydl:
                return ydl.extract_info(task.url, download=True)

        try:
            info = run_extract(cfg)
        except TaskAborted:
            raise
        except Exception as exc:
            if cancel_event.is_set():
                raise TaskAborted()
            message = str(exc)
            message_low = message.lower()
            subtitle_problem = ("subtitle" in message_low and
                                ("unable to download" in message_low or "http error" in message_low))
            if not subtitle_problem:
                raise
            # Sites sometimes throttle/fail subtitle requests while the video itself
            # is still downloadable.  Treat subtitles as optional instead of losing
            # the whole download.
            log_line(f"字幕下载失败，改为无字幕重试: {task.url}: {message[:300]}")
            task.log_tail.append("字幕下载失败，已自动关闭字幕并重试视频下载")
            task.phase = "字幕不可用，重试视频下载"
            task.progress = 0.0
            retry_cfg = dict(cfg)
            retry_cfg["write_subtitles"] = False
            retry_cfg["auto_subtitles"] = False
            info = run_extract(retry_cfg)
        if cancel_event.is_set() and task.id not in self.tasks:
            raise TaskAborted()
        info = info if isinstance(info, dict) else {}
        capture_info(info)
        final_path = self._resolve_final_path(info, task.video_id, final_state.get("filepath", ""), started_at, task_dir)
        with self._lock:
            if self.tasks.get(task.id) is not task:
                return
            task.filename = str(final_path) if final_path else task.filename
            if final_path:
                try:
                    task.file_size = float(final_path.stat().st_size)
                except OSError:
                    task.file_size = 0
            task.progress = 100.0
            task.phase = ""
            task.speed = 0
            task.eta = 0
            task.status = "completed"
            task.completed_at = time.time()
            task.error = ""
            task.error_raw = ""
            try:
                self.active_order.remove(task.id)
            except ValueError:
                pass
            if task.id in self.history_order:
                self.history_order.remove(task.id)
            self.history_order.insert(0, task.id)
            while len(self.history_order) > self.history_limit:
                old = self.history_order.pop()
                if old in self.tasks and self.tasks.get(old) is not task:
                    self.tasks.pop(old, None)
        self.save_history()
        log_line(f"下载完成: {task.title} -> {task.filename}")
        self._notify("task_completed", task.id)

    @staticmethod
    def _resolve_final_path(info: dict[str, Any], video_id: str, pp_path: str,
                            started_at: float, task_dir: Path) -> Optional[Path]:
        candidates: list[Path] = []
        if pp_path:
            candidates.append(Path(pp_path))
        for d in (info.get("requested_downloads") or []):
            if isinstance(d, dict):
                for key in ("filepath", "__filename"):
                    if d.get(key):
                        candidates.append(Path(d[key]))
        if info.get("filepath"):
            candidates.append(Path(info["filepath"]))
        media_exts = {".mp4", ".mkv", ".webm", ".mp3", ".m4a", ".flac", ".wav", ".opus", ".ogg",
                      ".mov", ".avi", ".ts", ".m4v", ".3gp", ".flv", ".aac"}
        valid = [p for p in candidates if p.exists() and p.is_file() and p.suffix.lower() in media_exts]
        if valid:
            valid.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            return valid[0]
        if video_id:
            found: list[Path] = []
            try:
                for p in task_dir.rglob(f"*[{video_id}]*"):
                    if p.is_file() and p.suffix.lower() in media_exts and p.stat().st_mtime >= started_at - 10:
                        found.append(p)
            except OSError:
                pass
            if found:
                found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                return found[0]
        for p in candidates:
            if p.exists() and p.is_file():
                return p
        return None


# ---------------------------------------------------------------------------
# PO Token server
# ---------------------------------------------------------------------------

class PotServer:
    """Manages a local bgutil HTTP PO-token server (best effort)."""

    def __init__(self, config: Config, logger: Callable[[str], None] = log_line):
        self.config = config
        self.logger = logger
        self.status = "stopped"
        self.message = "未启动"
        self.proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self._log_fh = None
        self._owned = False
        self._run_token = 0
        self._cancel_event = threading.Event()
        self._ensure_lock = threading.Lock()

    def _url(self) -> tuple[str, int]:
        url = str(self.config.get("pot_url") or "http://127.0.0.1:4416")
        p = urlparse(url)
        return p.hostname or "127.0.0.1", int(p.port or 4416)

    def ping(self) -> bool:
        import http.client
        host, port = self._url()
        conn = None
        try:
            conn = http.client.HTTPConnection(host, port, timeout=1.5)
            conn.request("GET", "/ping")
            resp = conn.getresponse()
            resp.read(4096)
            return resp.status == 200
        except Exception:
            return False
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

    @staticmethod
    def _terminate(proc: Optional[subprocess.Popen], owned: bool = True) -> None:
        if proc is None or not owned:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=3)
                    except Exception:
                        pass
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    @staticmethod
    def _close_fh(fh: Any) -> None:
        if fh is not None:
            try:
                fh.close()
            except Exception:
                pass

    def _start_run(self) -> tuple[int, threading.Event]:
        with self._lock:
            self._run_token += 1
            token = self._run_token
            cancel = threading.Event()
            self._cancel_event = cancel
            self.status = "starting"
            self.message = "正在启动 PO Token 服务…"
        return token, cancel

    def _is_current(self, token: int) -> bool:
        with self._lock:
            return token == self._run_token

    def ensure_async(self) -> None:
        token, cancel = self._start_run()
        threading.Thread(target=self._ensure_worker, args=(token, cancel),
                         name="tf-pot-start", daemon=True).start()

    def ensure(self) -> bool:
        token, cancel = self._start_run()
        return self._ensure_worker(token, cancel)

    def _ensure_worker(self, token: int, cancel: threading.Event) -> bool:
        # Serialize start/stop attempts.  A cancelled run never writes state or
        # leaves a child process behind, even if the user toggles the option
        # immediately after launch.
        with self._ensure_lock:
            if cancel.is_set() or not self._is_current(token):
                return False
            if self.ping():
                with self._lock:
                    if cancel.is_set() or token != self._run_token:
                        return False
                    self.status = "running"
                    self.message = "已连接本地 PO Token 服务"
                return True
            server_dir = RUNTIME_DIR / "bgutil-server"
            main_js = server_dir / "build" / "main.js"
            node = find_node()
            if not node:
                with self._lock:
                    if token == self._run_token:
                        self.status = "error"
                        self.message = "未找到 Node.js，PO Token 服务不可用"
                return False
            if not main_js.exists():
                with self._lock:
                    if token == self._run_token:
                        self.status = "error"
                        self.message = "缺少 runtime\\bgutil-server 服务文件"
                return False

            # Clean up a process left from a superseded run.
            with self._lock:
                old_proc, old_owned, old_fh = self.proc, self._owned, self._log_fh
                self.proc = None
                self._log_fh = None
                self._owned = False
            self._terminate(old_proc, old_owned)
            self._close_fh(old_fh)

            with self._lock:
                if cancel.is_set() or token != self._run_token:
                    return False
                self.status = "starting"
                self.message = "正在启动 PO Token 服务…"

            host, port = self._url()
            args = [str(node), str(main_js), "--port", str(port), "--host", host]
            fh = None
            proc: Optional[subprocess.Popen] = None
            success = False
            try:
                with self._lock:
                    if cancel.is_set() or token != self._run_token:
                        return False
                    try:
                        fh = open(POT_LOG_FILE, "ab")
                        flags = CREATE_NO_WINDOW if os.name == "nt" else 0
                        proc = subprocess.Popen(
                            args, cwd=str(server_dir), stdin=subprocess.DEVNULL,
                            stdout=fh, stderr=subprocess.STDOUT, creationflags=flags,
                        )
                    except OSError as exc:
                        self._close_fh(fh)
                        fh = None
                        self.status = "error"
                        self.message = f"启动 PO Token 服务失败: {exc}"
                        self.logger(f"启动 PO Token 服务失败: {exc}")
                        return False
                    self._log_fh = fh
                    self.proc = proc
                    self._owned = True

                deadline = time.time() + 45
                while time.time() < deadline:
                    if cancel.is_set() or not self._is_current(token):
                        return False
                    if self.ping():
                        with self._lock:
                            if cancel.is_set() or token != self._run_token:
                                return False
                            self.status = "running"
                            self.message = f"运行中（端口 {port}）"
                            self.logger(f"PO Token 服务已启动，端口 {port}，pid={proc.pid}")
                            success = True
                        return True
                    if proc.poll() is not None:
                        with self._lock:
                            if token == self._run_token:
                                self.status = "error"
                                self.message = f"PO Token 服务退出（代码 {proc.returncode}）"
                                self.logger(f"PO Token 服务启动失败，退出码 {proc.returncode}")
                        return False
                    time.sleep(0.5)
                with self._lock:
                    if token == self._run_token:
                        self.status = "error"
                        self.message = "PO Token 服务启动超时"
                        self.logger("PO Token 服务启动超时")
                return False
            finally:
                if not success:
                    self._terminate(proc, True)
                    self._close_fh(fh)
                    with self._lock:
                        if self.proc is proc:
                            self.proc = None
                            self._log_fh = None
                            self._owned = False

    def stop(self) -> None:
        with self._lock:
            self._run_token += 1
            self._cancel_event.set()
            proc, owned, fh = self.proc, self._owned, self._log_fh
            self.proc = None
            self._log_fh = None
            self._owned = False
            self.status = "stopped"
            self.message = "未启动"
        self._terminate(proc, owned)
        self._close_fh(fh)


# ---------------------------------------------------------------------------
# Conversion (ffmpeg)
# ---------------------------------------------------------------------------

CONVERSION_TARGETS: list[tuple[str, str, str]] = [
    ("mp3", "MP3 音频 (192 kbps)", ".mp3"),
    ("m4a", "M4A 音频 (AAC 192 kbps)", ".m4a"),
    ("wav", "WAV 无损音频", ".wav"),
    ("flac", "FLAC 无损音频", ".flac"),
    ("mp4_h264", "MP4 视频 (H.264 + AAC)", ".mp4"),
    ("mkv_copy", "MKV 视频（复制音视频流）", ".mkv"),
    ("webm_vp9", "WebM 视频 (VP9 + Opus)", ".webm"),
    ("gif", "GIF 动图 (480px, 12fps)", ".gif"),
]
CONVERSION_LABELS = {k: label for k, label, _ in CONVERSION_TARGETS}
CONVERSION_EXTS = {k: ext for k, _, ext in CONVERSION_TARGETS}


def probe_duration(path: Path) -> float:
    ffprobe = find_ffprobe()
    if not ffprobe:
        return 0.0
    try:
        cp = subprocess.run(
            [str(ffprobe), "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=20, creationflags=CREATE_NO_WINDOW,
        )
        return float((cp.stdout or "").strip().splitlines()[0])
    except Exception:
        return 0.0


def convert_file(src: Path | str, target: str, output_dir: Path | str,
                 progress_cb: Callable[[float, str], None] | None = None,
                 log_cb: Callable[[str], None] | None = None) -> Path:
    src_p = Path(src)
    if not src_p.is_file():
        raise RuntimeError(f"输入文件不存在: {src_p}")
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("缺少 ffmpeg，无法转换。")
    if target not in CONVERSION_EXTS:
        raise RuntimeError(f"未知的转换目标: {target}")
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ext = CONVERSION_EXTS[target]
    out = out_dir / f"{src_p.stem}{ext}"
    if out.resolve() == src_p.resolve():
        out = out_dir / f"{src_p.stem} (转换){ext}"
    args: list[str] = [str(ffmpeg), "-hide_banner", "-y", "-progress", "pipe:1", "-nostats", "-i", str(src_p)]
    if target == "mp3":
        args += ["-vn", "-c:a", "libmp3lame", "-b:a", "192k", "-id3v2_version", "3"]
    elif target == "m4a":
        args += ["-vn", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
    elif target == "wav":
        args += ["-vn", "-c:a", "pcm_s16le"]
    elif target == "flac":
        args += ["-vn", "-c:a", "flac"]
    elif target == "mp4_h264":
        args += ["-c:v", "libx264", "-preset", "medium", "-crf", "20",
                 "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
    elif target == "mkv_copy":
        args += ["-c", "copy"]
    elif target == "webm_vp9":
        args += ["-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-c:a", "libopus", "-b:a", "128k"]
    elif target == "gif":
        args += ["-vf", "fps=12,scale=480:-1:flags=lanczos", "-loop", "0"]
    args += [str(out)]
    duration = probe_duration(src_p)
    if log_cb:
        log_cb(" ".join(args))
    flags = CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen(
        args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        text=True, encoding="utf-8", errors="replace", creationflags=flags,
    )
    tail: deque[str] = deque(maxlen=40)
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip("\r\n")
        tail.append(line)
        if progress_cb:
            if line.startswith(("out_time_ms=", "out_time_us=")):
                try:
                    us = int(line.split("=", 1)[1])
                    if duration > 0:
                        progress_cb(min(100.0, max(0.0, us / 1_000_000.0 / duration * 100.0)), "转换中")
                except ValueError:
                    pass
            elif line.startswith("progress=end"):
                progress_cb(100.0, "完成")
    proc.wait()
    if proc.returncode != 0:
        err = "\n".join(list(tail)[-20:])
        raise RuntimeError(f"ffmpeg 转换失败（退出码 {proc.returncode}）\n{err}")
    if not out.exists():
        raise RuntimeError("ffmpeg 已结束但没有生成输出文件")
    if progress_cb:
        progress_cb(100.0, "完成")
    return out
