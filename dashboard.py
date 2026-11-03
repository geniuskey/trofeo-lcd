"""PC status + Claude / Codex usage dashboard for the Trofeo Vision 9.16 LCD."""

import argparse
import base64
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone
from functools import cache
from pathlib import Path

import psutil
from PIL import Image, ImageChops, ImageDraw, ImageFont

from lcd import HEIGHT, WIDTH, LcdError, TrofeoLcd

HOME = Path.home()
CLAUDE_DIR = HOME / ".claude"
CODEX_DIR = HOME / ".codex"
FONTS = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"

BG = (6, 8, 13)
CARD = (15, 19, 28)
EDGE = (27, 33, 46)
TRACK = (33, 40, 56)
GRID = (24, 30, 42)
TEXT = (238, 241, 247)
MUTED = (136, 146, 166)
DIM = (78, 87, 106)
C_CPU = (82, 168, 255)
C_GPU = (118, 214, 128)
C_RAM = (178, 132, 255)
C_NET = (64, 210, 228)
C_DISK = (255, 128, 186)
C_DRIVE = (120, 138, 170)
C_CLAUDE = (217, 119, 87)
C_CODEX = (124, 140, 255)
OK = (96, 214, 140)
WARN = (255, 184, 64)
CRIT = (255, 86, 86)

I_CPU, I_GPU, I_RAM, I_NET, I_DISK = "", "", "", "", ""
I_TEMP, I_POWER, I_RESET, I_WARN = "", "", "", ""

HISTORY = 90
SS = 2
M, G, P = 14, 12, 20


@cache
def font(name: str, size: int, variation: str | None = None) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONTS / name), size)
    if variation:
        f.set_variation_by_name(variation)
    return f


def num(size: int, weight: str = "SemiBold") -> ImageFont.FreeTypeFont:
    return font("bahnschrift.ttf", size, weight)


def ui(size: int, weight: str = "Semibold Text") -> ImageFont.FreeTypeFont:
    return font("SegUIVar.ttf", size, weight)


def icon(size: int) -> ImageFont.FreeTypeFont:
    return font("SegoeIcons.ttf", size)


@cache
def digit_w(f: ImageFont.FreeTypeFont) -> float:
    return max(f.getlength(ch) for ch in "0123456789")


def advances(s: str, f: ImageFont.FreeTypeFont, tnum: bool, track: float) -> list[float]:
    return [(digit_w(f) if tnum and ch.isdigit() else f.getlength(ch)) + track for ch in s]


def tw(s: str, f: ImageFont.FreeTypeFont, tnum: bool = False, track: float = 0) -> float:
    if not tnum and not track:
        return f.getlength(s)
    return sum(advances(s, f, tnum, track)) - track if s else 0


@cache
def gradient(w: int, h: int, top: float, bottom: float) -> Image.Image:
    lut = [round((top + (bottom - top) * i / 255) * 255) for i in range(256)]
    return Image.linear_gradient("L").resize((w, h)).point(lut)


def mix(a, b, t: float):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def level(pct: float, base, warn: float = 75, crit: float = 90):
    if pct >= crit:
        return CRIT
    if pct >= warn:
        return WARN
    return base


def fmt_rate(bps: float) -> tuple[str, str]:
    for unit in ("B/s", "KB/s", "MB/s", "GB/s"):
        if bps < 1000 or unit == "GB/s":
            return (f"{bps:.0f}" if unit == "B/s" or bps >= 100 else f"{bps:.1f}"), unit
        bps /= 1024
    return "", ""


def fmt_tokens(n: float) -> str:
    if n >= 1e9:
        return f"{n / 1e9:.2f}B"
    if n >= 1e6:
        return f"{n / 1e6:.1f}M"
    if n >= 1e3:
        return f"{n / 1e3:.0f}K"
    return f"{n:.0f}"


def fmt_span(sec: float) -> str:
    d, rem = divmod(int(max(sec, 0)), 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m:02d}m"
    return f"{m}m"


def cpu_name() -> str:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            name = winreg.QueryValueEx(k, "ProcessorNameString")[0]
    except OSError:
        return ""
    return " ".join(re.sub(r"\(R\)|\(TM\)|\d+th Gen|Intel|AMD|Core|CPU|Processor|\d+-Core|@.*", "", name).split())


def today_start_utc() -> datetime:
    return datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def parse_ts(s: str) -> datetime | None:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


# ---------------------------------------------------------------- system stats

class SystemStats:
    def __init__(self) -> None:
        self.cpu: deque[float] = deque(maxlen=HISTORY)
        self.gpu: deque[float] = deque(maxlen=HISTORY)
        self.net_down: deque[float] = deque(maxlen=HISTORY)
        self.net_up: deque[float] = deque(maxlen=HISTORY)
        self.disk_read: deque[float] = deque(maxlen=HISTORY)
        self.disk_write: deque[float] = deque(maxlen=HISTORY)
        self.cores: list[float] = []
        self.ram_pct = self.ram_used = self.ram_total = 0.0
        self.drives: list[tuple[str, float, float]] = []
        self.gpu_info: dict = {}
        self.gpu_name = ""
        self.cpu_name = cpu_name()
        self._net = psutil.net_io_counters()
        self._disk = psutil.disk_io_counters()
        self._t = time.monotonic()
        psutil.cpu_percent(percpu=True)
        self._nvml = self._init_nvml()
        self._tick = 0
        self._scan_drives()

    def _init_nvml(self):
        try:
            import pynvml

            pynvml.nvmlInit()
            h = pynvml.nvmlDeviceGetHandleByIndex(0)
            name = pynvml.nvmlDeviceGetName(h)
            name = name.decode() if isinstance(name, bytes) else name
            self.gpu_name = name.replace("NVIDIA", "").replace("GeForce", "").strip()
            return pynvml, h
        except Exception:
            return None

    def _scan_drives(self) -> None:
        drives = []
        for part in psutil.disk_partitions():
            if "fixed" not in part.opts:
                continue
            try:
                u = psutil.disk_usage(part.mountpoint)
            except OSError:
                continue
            drives.append((part.mountpoint.rstrip(":\\/")[:2] or part.mountpoint, u.percent, u.free / 2**30))
        self.drives = drives

    def update(self) -> None:
        now = time.monotonic()
        dt = max(now - self._t, 1e-3)
        self._t = now

        self.cores = psutil.cpu_percent(percpu=True)
        self.cpu.append(sum(self.cores) / len(self.cores))

        vm = psutil.virtual_memory()
        self.ram_pct, self.ram_used, self.ram_total = vm.percent, vm.used / 2**30, vm.total / 2**30

        net = psutil.net_io_counters()
        self.net_down.append(max(net.bytes_recv - self._net.bytes_recv, 0) / dt)
        self.net_up.append(max(net.bytes_sent - self._net.bytes_sent, 0) / dt)
        self._net = net

        disk = psutil.disk_io_counters()
        if disk and self._disk:
            self.disk_read.append(max(disk.read_bytes - self._disk.read_bytes, 0) / dt)
            self.disk_write.append(max(disk.write_bytes - self._disk.write_bytes, 0) / dt)
        self._disk = disk

        self._tick += 1
        if self._tick % 30 == 0:
            self._scan_drives()

        if self._nvml:
            nv, h = self._nvml
            try:
                util = nv.nvmlDeviceGetUtilizationRates(h)
                mem = nv.nvmlDeviceGetMemoryInfo(h)
                info = {
                    "util": util.gpu,
                    "temp": nv.nvmlDeviceGetTemperature(h, nv.NVML_TEMPERATURE_GPU),
                    "power": nv.nvmlDeviceGetPowerUsage(h) / 1000,
                    "mem_used": mem.used / 2**30,
                    "mem_total": mem.total / 2**30,
                }
                self.gpu_info = info
                self.gpu.append(info["util"])
            except nv.NVMLError:
                pass


# ---------------------------------------------------------------- AI usage

class UsageWindow:
    def __init__(self, length: float, label: str = "") -> None:
        self.length = length
        self.label = label
        self.pct: float | None = None
        self.reset: datetime | None = None
        self.severity = ""

    def state(self) -> tuple[float | None, float | None, float | None]:
        """(used %, elapsed fraction of the window, seconds until reset)"""
        if self.pct is None:
            return None, None, None
        if self.reset is None:
            return self.pct, None, None
        left = (self.reset - datetime.now(timezone.utc)).total_seconds()
        if left <= 0:
            return 0.0, None, None
        return self.pct, min(max(1 - left / self.length, 0.0), 1.0), left


class ClaudeUsage:
    URL = "https://api.anthropic.com/api/oauth/usage"

    def __init__(self) -> None:
        self.five = UsageWindow(5 * 3600)
        self.week = UsageWindow(7 * 86400)
        self.scoped: list[UsageWindow] = []
        self.plan = ""
        self.error = ""
        self.updated: float = 0
        self.hourly_in = [0] * 24
        self.hourly_out = [0] * 24
        self._seen: set[str] = set()
        self._offsets: dict[Path, int] = {}
        self._day = None

    @property
    def tok_in(self) -> int:
        return sum(self.hourly_in)

    @property
    def tok_out(self) -> int:
        return sum(self.hourly_out)

    def fetch_limits(self) -> None:
        try:
            creds = json.loads((CLAUDE_DIR / ".credentials.json").read_text(encoding="utf-8"))["claudeAiOauth"]
            tier = re.search(r"max_(\d+x)", creds.get("rateLimitTier") or "")
            self.plan = f"Max {tier.group(1)}" if tier else (creds.get("subscriptionType") or "").title()
            req = urllib.request.Request(self.URL, headers={
                "Authorization": f"Bearer {creds['accessToken']}",
                "anthropic-beta": "oauth-2025-04-20",
                "User-Agent": "trofeo-dash",
            })
            data = json.loads(urllib.request.urlopen(req, timeout=10).read())
            for key, win in (("five_hour", self.five), ("seven_day", self.week)):
                d = data.get(key) or {}
                win.pct = d.get("utilization")
                win.reset = parse_ts(d.get("resets_at") or "")
                win.severity = ""
            scoped = []
            for lim in data.get("limits") or []:
                kind, sev = lim.get("kind"), lim.get("severity") or ""
                if kind == "session":
                    self.five.severity = sev
                elif kind == "weekly_all":
                    self.week.severity = sev
                elif kind == "weekly_scoped":
                    model = ((lim.get("scope") or {}).get("model") or {}).get("display_name")
                    win = UsageWindow(7 * 86400, model or "Scoped")
                    win.pct, win.reset, win.severity = lim.get("percent"), parse_ts(lim.get("resets_at") or ""), sev
                    scoped.append(win)
            self.scoped = scoped
            self.error = ""
            self.updated = time.time()
        except urllib.error.HTTPError as e:
            self.error = "expired" if e.code in (401, 403) else f"HTTP {e.code}"
        except (FileNotFoundError, KeyError):
            self.error = "no login"
        except OSError:
            self.error = "offline"
        except Exception:
            self.error = "error"

    def scan_tokens(self) -> None:
        start = today_start_utc()
        if self._day != start:
            self._day = start
            self._seen.clear()
            self._offsets.clear()
            self.hourly_in = [0] * 24
            self.hourly_out = [0] * 24
        cutoff = start.timestamp()
        for path in (CLAUDE_DIR / "projects").rglob("*.jsonl"):
            try:
                st = path.stat()
            except OSError:
                continue
            if st.st_mtime < cutoff:
                continue
            off = self._offsets.get(path, 0)
            if st.st_size <= off:
                continue
            with open(path, "rb") as f:
                f.seek(off)
                chunk = f.read()
            end = chunk.rfind(b"\n") + 1
            self._offsets[path] = off + end
            for line in chunk[:end].splitlines():
                if b'"usage"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                msg = rec.get("message") or {}
                usage = msg.get("usage")
                mid = msg.get("id")
                ts = parse_ts(rec.get("timestamp", ""))
                if not usage or not mid or mid in self._seen or not ts or ts < start:
                    continue
                self._seen.add(mid)
                hour = ts.astimezone().hour
                self.hourly_in[hour] += (usage.get("input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0)
                self.hourly_out[hour] += usage.get("output_tokens") or 0


class CodexUsage:
    def __init__(self) -> None:
        self.five = UsageWindow(5 * 3600)
        self.week = UsageWindow(7 * 86400)
        self.scoped: list[UsageWindow] = []
        self.plan = ""
        self.limited = ""
        self.error = ""
        self.updated: float = 0
        self.hourly_in = [0] * 24
        self.hourly_out = [0] * 24
        self._files: dict[Path, tuple[int, dict | None]] = {}
        self._latest_ts = ""
        self._day = None

    @property
    def tok_in(self) -> int:
        return sum(self.hourly_in)

    @property
    def tok_out(self) -> int:
        return sum(self.hourly_out)

    def _read_plan(self) -> None:
        try:
            auth = json.loads((CODEX_DIR / "auth.json").read_text(encoding="utf-8"))
            claims = auth.get("tokens", {}).get("id_token", "")
            if isinstance(claims, str) and claims.count(".") == 2:
                body = claims.split(".")[1]
                body += "=" * (-len(body) % 4)
                info = json.loads(base64.urlsafe_b64decode(body)).get("https://api.openai.com/auth", {})
                self.plan = (info.get("chatgpt_plan_type") or "").title()
        except Exception:
            pass

    def scan(self) -> None:
        start = today_start_utc()
        if self._day != start:
            self._day = start
            self._files.clear()
            self.hourly_in = [0] * 24
            self.hourly_out = [0] * 24
        cutoff = start.timestamp() - 86400 * 7
        sessions = CODEX_DIR / "sessions"
        if not sessions.exists():
            self.error = "no data"
            return
        if not self.plan:
            self._read_plan()

        for path in sessions.rglob("rollout-*.jsonl"):
            try:
                st = path.stat()
            except OSError:
                continue
            if st.st_mtime < cutoff:
                continue
            size, prev = self._files.get(path, (0, None))
            if st.st_size <= size:
                continue
            with open(path, "rb") as f:
                f.seek(size)
                chunk = f.read()
            end = chunk.rfind(b"\n") + 1
            for line in chunk[:end].splitlines():
                if b'"token_count"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                payload = rec.get("payload") or {}
                if payload.get("type") != "token_count":
                    continue
                ts_s = rec.get("timestamp", "")
                ts = parse_ts(ts_s)
                total = (payload.get("info") or {}).get("total_token_usage")
                if total and ts:
                    if ts >= start:
                        base = prev or {}
                        hour = ts.astimezone().hour
                        self.hourly_in[hour] += max(
                            (total.get("input_tokens", 0) - total.get("cached_input_tokens", 0))
                            - (base.get("input_tokens", 0) - base.get("cached_input_tokens", 0)), 0)
                        self.hourly_out[hour] += max(total.get("output_tokens", 0) - base.get("output_tokens", 0), 0)
                    prev = total
                rl = payload.get("rate_limits")
                if rl and (rl.get("primary") or rl.get("secondary")) and ts_s >= self._latest_ts:
                    self._latest_ts = ts_s
                    self.limited = rl.get("rate_limit_reached_type") or ""
                    if rl.get("plan_type"):
                        self.plan = rl["plan_type"].title()
                    for key, win in (("primary", self.five), ("secondary", self.week)):
                        d = rl.get(key) or {}
                        win.pct = d.get("used_percent")
                        if d.get("window_minutes"):
                            win.length = d["window_minutes"] * 60
                        r = d.get("resets_at")
                        win.reset = datetime.fromtimestamp(r, timezone.utc) if r else None
                    self.updated = ts.timestamp() if ts else 0
            self._files[path] = (size + end, prev)
        self.error = "limited" if self.limited else "" if self.five.pct is not None else "no data"


class UsagePoller(threading.Thread):
    def __init__(self, claude: ClaudeUsage, codex: CodexUsage, interval: int) -> None:
        super().__init__(daemon=True)
        self.claude, self.codex, self.interval = claude, codex, interval

    def run(self) -> None:
        last_api = 0.0
        while True:
            now = time.time()
            if now - last_api >= self.interval:
                self.claude.fetch_limits()
                last_api = now
            for job in (self.claude.scan_tokens, self.codex.scan):
                try:
                    job()
                except Exception as e:
                    print(f"[usage] {job.__qualname__}: {e}")
            time.sleep(15)


# ---------------------------------------------------------------- rendering

class Canvas:
    """Shapes are drawn supersampled for anti-aliasing; text is drawn afterwards at native size."""

    def __init__(self) -> None:
        self.img = Image.new("RGB", (WIDTH * SS, HEIGHT * SS), BG)
        self.d = ImageDraw.Draw(self.img)
        self.texts: list[tuple] = []

    def rect(self, box, r: float = 0, fill=None, outline=None, width: float = 0) -> None:
        x0, y0, x1, y1 = (round(v * SS) for v in box)
        if x1 - x0 < 1 or y1 - y0 < 1:
            return
        r = min(r * SS, (x1 - x0) / 2, (y1 - y0) / 2)
        self.d.rounded_rectangle((x0, y0, x1 - 1, y1 - 1), radius=int(r), fill=fill, outline=outline,
                                 width=round(width * SS) if outline else 0)

    def line(self, pts, fill, width: float) -> None:
        self.d.line([(x * SS, y * SS) for x, y in pts], fill=fill, width=round(width * SS), joint="curve")

    def circle(self, cx: float, cy: float, r: float, fill) -> None:
        self.d.ellipse(((cx - r) * SS, (cy - r) * SS, (cx + r) * SS, (cy + r) * SS), fill=fill)

    def area(self, pts, base: float, box, color, top: float, bottom: float) -> None:
        bx, by = round(box[0] * SS), round(box[1] * SS)
        w, h = round(box[2] * SS) - bx, round(box[3] * SS) - by
        mask = Image.new("L", (w, h), 0)
        poly = [(x * SS - bx, y * SS - by) for x, y in pts]
        poly += [(poly[-1][0], base * SS - by), (poly[0][0], base * SS - by)]
        ImageDraw.Draw(mask).polygon(poly, fill=255)
        self.img.paste(color, (bx, by, bx + w, by + h), ImageChops.multiply(mask, gradient(w, h, top, bottom)))

    def text(self, xy, s: str, f, fill, anchor: str = "la", tnum: bool = False, track: float = 0) -> None:
        self.texts.append((xy, s, f, fill, anchor, tnum, track))

    def finish(self) -> Image.Image:
        out = self.img.reduce(SS)
        d = ImageDraw.Draw(out)
        for (x, y), s, f, fill, anchor, tnum, track in self.texts:
            if not tnum and not track:
                d.text((x, y), s, font=f, fill=fill, anchor=anchor)
                continue
            ws = advances(s, f, tnum, track)
            x -= {"l": 0, "m": (sum(ws) - track) / 2, "r": sum(ws) - track}[anchor[0]]
            for ch, w in zip(s, ws):
                d.text((x + (w - track) / 2, y), ch, font=f, fill=fill, anchor="m" + anchor[1])
                x += w
        return out


class Renderer:
    def __init__(self, sysstats: SystemStats, claude: ClaudeUsage, codex: CodexUsage) -> None:
        self.s, self.claude, self.codex = sysstats, claude, codex
        self.host = socket.gethostname()
        widths = [232, 224, 224, 224, 246]
        ai_w = (WIDTH - 2 * M - 6 * G - sum(widths)) // 2
        self.boxes, x = [], M
        for w in widths + [ai_w, ai_w]:
            self.boxes.append((x, M, x + w, HEIGHT - M))
            x += w + G

    def render(self) -> Image.Image:
        c = Canvas()
        clock, cpu, gpu, mem, io, claude, codex = self.boxes
        self.clock(c, clock)
        self.cpu(c, cpu)
        self.gpu(c, gpu)
        self.memory(c, mem)
        self.io(c, io)
        self.ai(c, claude, "Claude", C_CLAUDE, self.claude)
        self.ai(c, codex, "Codex", C_CODEX, self.codex)
        return c.finish()

    # ------------------------------------------------------------ primitives

    def card(self, c: Canvas, box) -> None:
        c.rect(box, 22, fill=CARD, outline=EDGE, width=1)

    def label(self, c: Canvas, x0: float, x1: float, y: float, text: str, glyph: str, color, note: str = "") -> None:
        fl = ui(19, "Semibold Text")
        c.text((x0, y), glyph, icon(22), color, "lm")
        c.text((x0 + 31, y), text, fl, MUTED, "lm", track=2.2)
        if note:
            fn = ui(19, "Regular")
            room = x1 - x0 - 31 - tw(text, fl, track=2.2) - 14
            if tw(note, fn) > room:
                words = note.split()
                i = max(range(len(words)), key=lambda k: sum(ch.isdigit() for ch in words[k]))
                cands = [" ".join(words[i:j]) for j in range(len(words), i, -1)]
                note = next((w for w in cands if tw(w, fn) <= room), words[i])
            c.text((x1, y), note, fn, DIM, "rm")

    def value(self, c: Canvas, x: float, y: float, val: str, unit: str, size: int, color=TEXT,
              anchor: str = "l") -> None:
        fv, fu = num(size), num(int(size * 0.42), "Regular")
        vw = tw(val, fv, tnum=True)
        total = vw + (tw(unit, fu) + size * 0.07 if unit else 0)
        x -= {"l": 0, "m": total / 2, "r": total}[anchor]
        c.text((x, y), val, fv, color, "ls", tnum=True)
        if unit:
            c.text((x + vw + size * 0.07, y), unit, fu, MUTED, "ls")

    def bar(self, c: Canvas, box, pct: float | None, color) -> None:
        x0, y0, x1, y1 = box
        h = y1 - y0
        c.rect(box, h / 2, fill=TRACK)
        if pct:
            w = (x1 - x0) * min(max(pct, 0), 100) / 100
            c.rect((x0, y0, x0 + w, y1), h / 2, fill=color)

    def chart(self, c: Canvas, box, hist, top: float | None, color) -> None:
        x0, y0, x1, y1 = box
        for frac in (0.25, 0.5, 0.75):
            y = y1 - (y1 - y0) * frac
            c.line([(x0, y), (x1, y)], GRID, 1)
        c.line([(x0, y1), (x1, y1)], TRACK, 1.5)
        vals = list(hist)
        if len(vals) < 2:
            return
        top = top or max(max(vals) * 1.15, 1.0)
        step = (x1 - x0) / (HISTORY - 1)
        sx = x1 - (len(vals) - 1) * step
        pts = [(sx + i * step, y1 - min(v / top, 1.0) * (y1 - y0)) for i, v in enumerate(vals)]
        c.area(pts, y1, box, color, 0.42, 0.02)
        c.line(pts, color, 2.4)
        c.circle(*pts[-1], 4.5, color)

    def mirror(self, c: Canvas, box, upper, lower, cu, cl, floor: float) -> None:
        x0, y0, x1, y1 = box
        mid = (y0 + y1) / 2
        c.line([(x0, mid), (x1, mid)], TRACK, 1.5)
        a, b = list(upper), list(lower)
        if len(a) < 2:
            return
        top = max(max(a), max(b), floor) * 1.1
        step = (x1 - x0) / (HISTORY - 1)
        sx = x1 - (len(a) - 1) * step
        pa = [(sx + i * step, mid - min(v / top, 1.0) * (mid - y0)) for i, v in enumerate(a)]
        pb = [(sx + i * step, mid + min(v / top, 1.0) * (y1 - mid)) for i, v in enumerate(b)]
        c.area(pa, mid, (x0, y0, x1, mid), cu, 0.45, 0.04)
        c.area(pb, mid, (x0, mid, x1, y1), cl, 0.04, 0.45)
        c.line(pa, cu, 2)
        c.line(pb, cl, 2)

    # ------------------------------------------------------------ cards

    def clock(self, c: Canvas, box) -> None:
        x0, y0, x1, y1 = box
        cx = (x0 + x1) / 2
        now = datetime.now()
        f = num(150, "SemiBold")
        c.text((cx, y0 + 152), now.strftime("%H"), f, TEXT, "ms", tnum=True)
        c.text((cx, y0 + 282), now.strftime("%M"), num(150, "Light"), TEXT, "ms", tnum=True)
        sx0, sx1, sy = x0 + 34, x1 - 34, y0 + 306
        c.rect((sx0, sy - 1.5, sx1, sy + 1.5), 1.5, fill=TRACK)
        c.rect((sx0, sy - 1.5, sx0 + (sx1 - sx0) * now.second / 59, sy + 1.5), 1.5, fill=MUTED)
        c.text((cx, y0 + 344), now.strftime("%a  %b %d").upper(), ui(22, "Semibold Text"), TEXT, "mm", track=2)
        up = fmt_span(time.time() - psutil.boot_time())
        c.text((cx, y1 - 52), self.host, ui(20, "Regular"), MUTED, "mm")
        c.text((cx, y1 - 24), f"up {up}", ui(20, "Regular"), DIM, "mm")

    def cpu(self, c: Canvas, box) -> None:
        s = self.s
        x0, y0, x1, y1 = box
        self.card(c, box)
        self.label(c, x0 + P, x1 - P, y0 + 34, "CPU", I_CPU, C_CPU, s.cpu_name or f"{len(s.cores)} threads")
        self.value(c, x0 + P, y0 + 132, f"{s.cpu[-1]:.0f}" if s.cpu else "—", "%", 86)
        cores = s.cores or [0.0]
        n, gap = len(cores), 3
        w = (x1 - x0 - 2 * P - gap * (n - 1)) / n
        by0, by1 = y0 + 158, y0 + 200
        for i, v in enumerate(cores):
            bx = x0 + P + i * (w + gap)
            c.rect((bx, by0, bx + w, by1), 2.5, fill=TRACK)
            c.rect((bx, by1 - (by1 - by0) * v / 100, bx + w, by1), 2.5, fill=mix(C_CPU, TEXT, v / 250))
        self.chart(c, (x0 + P, y0 + 226, x1 - P, y1 - P), s.cpu, 100, C_CPU)

    def gpu(self, c: Canvas, box) -> None:
        s, g = self.s, self.s.gpu_info
        x0, y0, x1, y1 = box
        self.card(c, box)
        self.label(c, x0 + P, x1 - P, y0 + 34, "GPU", I_GPU, C_GPU, s.gpu_name)
        if not g:
            self.value(c, x0 + P, y0 + 132, "—", "", 86, DIM)
            c.text((x0 + P, y0 + 180), "NVML unavailable", ui(20, "Regular"), DIM, "lm")
            return
        self.value(c, x0 + P, y0 + 132, f"{g['util']}", "%", 86)
        fs, fu, fi, y = num(30), num(18, "Regular"), icon(20), y0 + 190
        temp, power = f"{g['temp']}", f"{g['power']:.0f}"
        tcol = level(g["temp"], TEXT, 80, 88)
        c.text((x0 + P, y - 11), I_TEMP, fi, tcol if tcol != TEXT else MUTED, "lm")
        c.text((x0 + P + 22, y), temp, fs, tcol, "ls", tnum=True)
        c.text((x0 + P + 24 + tw(temp, fs, True), y), "°C", fu, MUTED, "ls")
        px = x1 - P - tw("W", fu) - 3 - tw(power, fs, True)
        c.text((px - 22, y - 11), I_POWER, fi, MUTED, "lm")
        c.text((px, y), power, fs, TEXT, "ls", tnum=True)
        c.text((x1 - P, y), "W", fu, MUTED, "rs")
        self.chart(c, (x0 + P, y0 + 226, x1 - P, y1 - P), s.gpu, 100, C_GPU)

    def memory(self, c: Canvas, box) -> None:
        s, g = self.s, self.s.gpu_info
        x0, y0, x1, y1 = box
        self.card(c, box)
        self.label(c, x0 + P, x1 - P, y0 + 34, "MEMORY", I_RAM, C_RAM)
        self.value(c, x0 + P, y0 + 132, f"{s.ram_pct:.0f}", "%", 86, level(s.ram_pct, TEXT, 85, 95))
        c.text((x0 + P, y0 + 168), f"{s.ram_used:.1f} / {s.ram_total:.0f} GB", num(23, "Regular"), MUTED, "ls")
        self.bar(c, (x0 + P, y0 + 184, x1 - P, y0 + 196), s.ram_pct, level(s.ram_pct, C_RAM, 85, 95))
        ly = y0 + 236
        if g:
            vp = g["mem_used"] / g["mem_total"] * 100
            c.text((x0 + P, ly), "VRAM", ui(19, "Semibold Text"), MUTED, "lm", track=2.2)
            c.text((x1 - P, ly + 9), f"{vp:.0f}%", num(30), level(vp, TEXT, 85, 95), "rs", tnum=True)
            c.text((x0 + P, ly + 30), f"{g['mem_used']:.1f} / {g['mem_total']:.0f} GB", num(20, "Regular"), MUTED, "lm")
            self.bar(c, (x0 + P, ly + 48, x1 - P, ly + 56), vp, level(vp, C_GPU, 85, 95))
        drives = s.drives[:8]
        if drives:
            dy0, dy1 = y1 - 92, y1 - 44
            worst = max(drives, key=lambda d: d[1])
            if worst[1] >= 90:
                wcol = level(worst[1], C_DRIVE, 90, 95)
                c.text((x0 + P, dy0 - 23), I_WARN, icon(19), wcol, "lm")
                c.text((x0 + P + 27, dy0 - 22), f"{worst[0]}: {worst[2]:.0f} GB free", ui(19, "Semibold Text"), wcol, "lm")
            else:
                c.text((x0 + P, dy0 - 22), "DRIVES", ui(19, "Semibold Text"), MUTED, "lm", track=2.2)
            n, gap = len(drives), 8
            w = (x1 - x0 - 2 * P - gap * (n - 1)) / n
            for i, (name, pct, _) in enumerate(drives):
                bx = x0 + P + i * (w + gap)
                col = level(pct, C_DRIVE, 90, 95)
                c.rect((bx, dy0, bx + w, dy1), 4, fill=TRACK)
                c.rect((bx, dy1 - (dy1 - dy0) * pct / 100, bx + w, dy1), 4, fill=col)
                c.text((bx + w / 2, dy1 + 18), name, ui(18, "Semibold Text"), MUTED if pct < 90 else col, "mm")

    def io(self, c: Canvas, box) -> None:
        s = self.s
        x0, y0, x1, y1 = box
        self.card(c, box)
        mid = (y0 + y1) / 2
        fs, fu, fl = num(28), num(17, "Regular"), ui(17, "Semibold Text")
        for top, title, glyph, color, a, b, la, lb in (
            (y0, "NETWORK", I_NET, C_NET, s.net_down, s.net_up, "DOWN", "UP"),
            (mid, "DISK", I_DISK, C_DISK, s.disk_read, s.disk_write, "READ", "WRITE"),
        ):
            self.label(c, x0 + P, x1 - P, top + 34, title, glyph, color)
            lower = mix(color, CARD, 0.4)
            for row, (hist, tag, tcol, vcol) in enumerate(((a, la, color, TEXT), (b, lb, lower, MUTED))):
                y = top + 76 + row * 30
                v, unit = fmt_rate(hist[-1] if hist else 0)
                c.text((x0 + P, y), tag, fl, tcol, "ls", track=1)
                c.text((x1 - P - tw(unit, fu) - 4, y), v, fs, vcol, "rs", tnum=True)
                c.text((x1 - P, y), unit, fu, DIM, "rs")
            self.mirror(c, (x0 + P, top + 122, x1 - P, top + 197), a, b, color, lower, 64 * 1024)

    def ai(self, c: Canvas, box, name: str, color, u) -> None:
        x0, y0, x1, y1 = box
        self.card(c, box)
        hy = y0 + 36
        c.rect((x0 + P, hy - 12, x0 + P + 5, hy + 12), 2.5, fill=color)
        fn, fp, fs = ui(30, "Semibold Display"), ui(16, "Semibold Text"), ui(18, "Regular")
        c.text((x0 + P + 16, hy), name, fn, TEXT, "lm")
        status, scol = self.status(u)
        sx = x1 - P - (tw(status, fs) + 22 if status else 0)
        tx, plan = x0 + P + 16 + tw(name, fn) + 12, u.plan.upper()
        pw = tw(plan, fp, track=1.5) + 20
        if plan and tx + pw <= sx:
            c.rect((tx, hy - 13, tx + pw, hy + 13), 13, fill=mix(CARD, color, 0.22))
            c.text((tx + pw / 2, hy + 1), plan, fp, color, "mm", track=1.5)
        if status:
            c.text((x1 - P, hy + 1), status, fs, scol, "rm")
            c.circle(x1 - P - tw(status, fs) - 12, hy + 1, 4, scol)

        for i, (title, win) in enumerate((("5 HOUR", u.five), ("WEEK", u.week))):
            self.window(c, x0 + P, x1 - P, y0 + 70 + i * 126, title, win, color)
        for win in u.scoped[:1]:
            self.scoped(c, x0 + P, x1 - P, y0 + 334, win, color)

        fy = y1 - 42
        c.line([(x0 + P, fy - 28), (x1 - P, fy - 28)], GRID, 1)
        tok = f"{fmt_tokens(u.tok_in)} in · {fmt_tokens(u.tok_out)} out"
        fk = num(20, "Regular")
        c.text((x1 - P, fy), tok, fk, MUTED, "rm")
        hourly = [a + b for a, b in zip(u.hourly_in, u.hourly_out)]
        top = max(max(hourly), 1)
        hx0, hx1, hy0, hy1 = x0 + P, x1 - P - tw(tok, fk) - 16, fy - 12, fy + 12
        gap = 2
        w = (hx1 - hx0 - gap * 23) / 24
        hour = datetime.now().hour
        for h, v in enumerate(hourly):
            bx = hx0 + h * (w + gap)
            if h > hour:
                c.rect((bx, hy1 - 2, bx + w, hy1), 1, fill=GRID)
                continue
            bh = max((hy1 - hy0) * v / top, 2)
            c.rect((bx, hy1 - bh, bx + w, hy1), 1.5, fill=color if h == hour else mix(color, CARD, 0.45))

    def window(self, c: Canvas, x0: float, x1: float, y: float, title: str, win: UsageWindow, color) -> None:
        pct, elapsed, left = win.state()
        c.text((x0, y + 14), title, ui(19, "Semibold Text"), MUTED, "lm", track=2.2)
        warn = None
        if pct is None:
            c.text((x1, y + 44), "—", num(58), DIM, "rs")
            fill = color
        else:
            fill = color
            if pct >= 90 or win.severity == "critical":
                fill = CRIT
            elif win.severity == "warning" or (elapsed and pct >= 20 and pct > elapsed * 100 + 10):
                fill = WARN
            if pct >= 100:
                warn = "limit reached"
            elif elapsed and elapsed >= 0.1 and pct > 0 and left:
                to_limit = (100 - pct) / (pct / (elapsed * win.length))
                if to_limit < left:
                    warn = f"limit in ~{fmt_span(to_limit)}"
            self.value(c, x1, y + 46, f"{pct:.0f}", "%", 58, fill if fill != color else TEXT, "r")
        by0, by1 = y + 60, y + 78
        self.bar(c, (x0, by0, x1, by1), pct, fill)
        if elapsed is not None:
            mx = x0 + (x1 - x0) * elapsed
            c.rect((mx - 3, by0 - 7, mx + 3, by1 + 7), 3, fill=CARD)
            c.rect((mx - 1.5, by0 - 5, mx + 1.5, by1 + 5), 1.5, fill=TEXT)
        fr = ui(22, "Regular")
        if left is not None:
            c.text((x0, y + 101), I_RESET, icon(18), MUTED, "lm")
            c.text((x0 + 26, y + 100), fmt_span(left), fr, TEXT, "lm")
            reset = win.reset.astimezone()
            when = reset.strftime("%H:%M") if left < 86400 else reset.strftime("%a %H:%M")
            c.text((x1, y + 100), warn or when, fr, (CRIT if pct >= 100 else WARN) if warn else DIM, "rm")
        elif pct is not None:
            c.text((x0, y + 100), "idle · starts on next use", fr, DIM, "lm")

    def scoped(self, c: Canvas, x0: float, x1: float, y: float, win: UsageWindow, color) -> None:
        pct = win.state()[0]
        fill = CRIT if win.severity == "critical" or (pct or 0) >= 90 else WARN if win.severity == "warning" else color
        fl, fv = ui(19, "Semibold Text"), num(26)
        val = f"{pct:.0f}%" if pct is not None else "—"
        room = x1 - x0 - tw(val, fv, True) - 90
        label = f"{win.label} week".upper()
        if tw(label, fl, track=2.2) > room:
            label = win.label.upper()
        while " " in label and tw(label, fl, track=2.2) > room:
            label = label.rsplit(" ", 1)[0]
        c.text((x0, y), label, fl, MUTED, "lm", track=2.2)
        c.text((x1, y + 9), val, fv, TEXT if fill == color else fill, "rs", tnum=True)
        self.bar(c, (x0 + tw(label, fl, track=2.2) + 14, y - 4, x1 - tw(val, fv, True) - 14, y + 4), pct, fill)

    def status(self, u) -> tuple[str, tuple]:
        if u.error:
            return u.error, CRIT if u.error in ("expired", "no login", "limited") else WARN
        if not u.updated:
            return "", DIM
        age = time.time() - u.updated
        if age > 600:
            return f"{fmt_span(age).split()[0]} ago", DIM
        return "live", OK


# ---------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", help="render one frame to a PNG file and exit")
    ap.add_argument("--no-rotate", action="store_true", help="do not rotate the picture 180 degrees")
    ap.add_argument("--interval", type=float, default=1.0, help="seconds between frames")
    ap.add_argument("--api-interval", type=int, default=120, help="seconds between Claude usage API calls")
    ap.add_argument("--quality", type=int, default=88)
    args = ap.parse_args()

    stats, claude, codex = SystemStats(), ClaudeUsage(), CodexUsage()
    renderer = Renderer(stats, claude, codex)

    if args.preview:
        claude.fetch_limits()
        claude.scan_tokens()
        codex.scan()
        for _ in range(3):
            time.sleep(0.5)
            stats.update()
        renderer.render().save(args.preview)
        return

    UsagePoller(claude, codex, args.api_interval).start()
    lcd = None
    while True:
        t0 = time.monotonic()
        stats.update()
        try:
            if lcd is None:
                lcd = TrofeoLcd()
                print("LCD connected")
            lcd.send_image(renderer.render(), quality=args.quality, rotate_180=not args.no_rotate)
        except (LcdError, Exception) as e:
            print(f"[lcd] {e}")
            if lcd:
                try:
                    lcd.close()
                except Exception:
                    pass
            lcd = None
            time.sleep(5)
        time.sleep(max(0.0, args.interval - (time.monotonic() - t0)))


if __name__ == "__main__":
    main()
