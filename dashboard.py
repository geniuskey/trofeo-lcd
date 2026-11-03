"""PC status + Claude / Codex usage dashboard for the Trofeo Vision 9.16 LCD."""

import argparse
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

import psutil
from PIL import Image, ImageDraw, ImageFont

from lcd import HEIGHT, WIDTH, LcdError, TrofeoLcd

HOME = Path.home()
CLAUDE_DIR = HOME / ".claude"
CODEX_DIR = HOME / ".codex"
FONTS = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"

BG = (8, 11, 18)
CARD = (18, 23, 34)
TRACK = (34, 41, 56)
TEXT = (236, 240, 247)
MUTED = (128, 138, 158)
DIM = (82, 90, 108)
C_CPU = (77, 163, 255)
C_GPU = (118, 214, 114)
C_RAM = (176, 124, 255)
C_NET = (64, 214, 220)
C_DISK = (255, 170, 77)
C_VRAM = (90, 200, 160)
C_CLAUDE = (217, 119, 87)
C_CODEX = (120, 160, 255)
AMBER = (255, 190, 60)
RED = (255, 84, 84)

HISTORY = 90
CLOCK_X1 = 276
AI_X0 = 1270


def font(name: str, size: int, variation: str | None = None) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONTS / name), size)
    if variation:
        f.set_variation_by_name(variation)
    return f


F_NUM_XL = font("bahnschrift.ttf", 150, "SemiBold")
F_NUM_L = font("bahnschrift.ttf", 64, "SemiBold")
F_NUM_M = font("bahnschrift.ttf", 34, "SemiBold")
F_NUM_S = font("bahnschrift.ttf", 26, "Regular")
F_LABEL = font("seguisb.ttf", 22)
F_TEXT = font("segoeui.ttf", 22)
F_TITLE = font("segoeuib.ttf", 34)
F_SMALL = font("segoeui.ttf", 19)


def mix(a, b, t: float):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def level_color(pct: float, base):
    if pct >= 90:
        return RED
    if pct >= 75:
        return AMBER
    return base


def fmt_rate(bps: float) -> str:
    for unit in ("B", "K", "M", "G"):
        if bps < 1000 or unit == "G":
            return f"{bps:.0f}{unit}" if unit == "B" or bps >= 100 else f"{bps:.1f}{unit}"
        bps /= 1024
    return ""


def fmt_tokens(n: float) -> str:
    if n >= 1e9:
        return f"{n / 1e9:.2f}B"
    if n >= 1e6:
        return f"{n / 1e6:.1f}M"
    if n >= 1e3:
        return f"{n / 1e3:.0f}K"
    return f"{n:.0f}"


def fmt_remaining(reset: datetime | None) -> str:
    if reset is None:
        return "-"
    sec = (reset - datetime.now(timezone.utc)).total_seconds()
    if sec <= 0:
        return "reset"
    d, rem = divmod(int(sec), 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m:02d}m"
    return f"{m}m"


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
        self.cpu = deque([0.0] * HISTORY, HISTORY)
        self.gpu = deque([0.0] * HISTORY, HISTORY)
        self.ram = deque([0.0] * HISTORY, HISTORY)
        self.vram = deque([0.0] * HISTORY, HISTORY)
        self.net = deque([0.0] * HISTORY, HISTORY)
        self.disk = deque([0.0] * HISTORY, HISTORY)
        self.cores = psutil.cpu_count(logical=False) or 0
        self.threads = psutil.cpu_count() or 0
        self.cpu_top = 0.0
        self.ram_used = self.ram_total = 0.0
        self.gpu_info: dict = {}
        self.net_down = self.net_up = 0.0
        self.disk_read = self.disk_write = 0.0
        self.disk_c = psutil.disk_usage("C:\\").percent
        self._net = psutil.net_io_counters()
        self._disk = psutil.disk_io_counters()
        self._t = time.monotonic()
        psutil.cpu_percent(percpu=True)
        self._nvml = self._init_nvml()
        self._tick = 0

    def _init_nvml(self):
        try:
            import pynvml

            pynvml.nvmlInit()
            return pynvml, pynvml.nvmlDeviceGetHandleByIndex(0)
        except Exception:
            return None

    def update(self) -> None:
        now = time.monotonic()
        dt = max(now - self._t, 1e-3)
        self._t = now

        per = psutil.cpu_percent(percpu=True)
        self.cpu.append(sum(per) / len(per))
        self.cpu_top = max(per)

        vm = psutil.virtual_memory()
        self.ram_used, self.ram_total = vm.used / 2**30, vm.total / 2**30
        self.ram.append(vm.percent)

        net = psutil.net_io_counters()
        self.net_down = (net.bytes_recv - self._net.bytes_recv) / dt
        self.net_up = (net.bytes_sent - self._net.bytes_sent) / dt
        self._net = net
        self.net.append(self.net_down)

        disk = psutil.disk_io_counters()
        if disk and self._disk:
            self.disk_read = (disk.read_bytes - self._disk.read_bytes) / dt
            self.disk_write = (disk.write_bytes - self._disk.write_bytes) / dt
        self._disk = disk
        self.disk.append(self.disk_read + self.disk_write)

        self._tick += 1
        if self._tick % 30 == 0:
            self.disk_c = psutil.disk_usage("C:\\").percent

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
                try:
                    info["fan"] = nv.nvmlDeviceGetFanSpeed(h)
                except nv.NVMLError:
                    pass
                self.gpu_info = info
                self.gpu.append(info["util"])
                self.vram.append(info["mem_used"] / info["mem_total"] * 100)
            except nv.NVMLError:
                pass


# ---------------------------------------------------------------- AI usage

class UsageWindow:
    def __init__(self, pct: float | None = None, reset: datetime | None = None) -> None:
        self.pct = pct
        self.reset = reset

    def current(self) -> float | None:
        if self.pct is not None and self.reset and self.reset <= datetime.now(timezone.utc):
            return 0.0
        return self.pct


class ClaudeUsage:
    URL = "https://api.anthropic.com/api/oauth/usage"

    def __init__(self) -> None:
        self.five = UsageWindow()
        self.week = UsageWindow()
        self.plan = ""
        self.error = ""
        self.updated: float = 0
        self.tok_in = self.tok_out = 0
        self._seen: set[str] = set()
        self._offsets: dict[Path, int] = {}
        self._day = None

    def fetch_limits(self) -> None:
        try:
            creds = json.loads((CLAUDE_DIR / ".credentials.json").read_text(encoding="utf-8"))["claudeAiOauth"]
            self.plan = (creds.get("subscriptionType") or "").title()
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
            self.error = ""
            self.updated = time.time()
        except urllib.error.HTTPError as e:
            self.error = "token expired" if e.code == 401 else f"HTTP {e.code}"
        except Exception as e:
            self.error = type(e).__name__

    def scan_tokens(self) -> None:
        start = today_start_utc()
        if self._day != start:
            self._day = start
            self._seen.clear()
            self._offsets.clear()
            self.tok_in = self.tok_out = 0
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
                self.tok_in += (usage.get("input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0)
                self.tok_out += usage.get("output_tokens") or 0


class CodexUsage:
    def __init__(self) -> None:
        self.five = UsageWindow()
        self.week = UsageWindow()
        self.plan = ""
        self.error = ""
        self.updated: float = 0
        self.tok_in = self.tok_out = 0
        self._files: dict[Path, tuple[int, dict]] = {}
        self._latest_ts = ""
        self._day = None

    def scan(self) -> None:
        start = today_start_utc()
        if self._day != start:
            self._day = start
            self._files.clear()
        cutoff = start.timestamp() - 86400 * 7
        sessions = CODEX_DIR / "sessions"
        if not sessions.exists():
            self.error = "no sessions"
            return
        try:
            auth = json.loads((CODEX_DIR / "auth.json").read_text(encoding="utf-8"))
            claims = auth.get("tokens", {}).get("id_token", "")
            if isinstance(claims, str) and claims.count(".") == 2:
                import base64

                body = claims.split(".")[1]
                body += "=" * (-len(body) % 4)
                info = json.loads(base64.urlsafe_b64decode(body)).get("https://api.openai.com/auth", {})
                self.plan = (info.get("chatgpt_plan_type") or "").title()
        except Exception:
            pass

        for path in sessions.rglob("rollout-*.jsonl"):
            try:
                st = path.stat()
            except OSError:
                continue
            if st.st_mtime < cutoff:
                continue
            size, state = self._files.get(path, (0, {"base": None, "last": None}))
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
                total = ((payload.get("info") or {}).get("total_token_usage")) or None
                if total and ts:
                    if ts < start:
                        state["base"] = total
                    else:
                        state["last"] = total
                rl = payload.get("rate_limits")
                if rl and ts_s >= self._latest_ts:
                    self._latest_ts = ts_s
                    for key, win in (("primary", self.five), ("secondary", self.week)):
                        d = rl.get(key) or {}
                        win.pct = d.get("used_percent")
                        r = d.get("resets_at")
                        win.reset = datetime.fromtimestamp(r, timezone.utc) if r else None
                    self.updated = ts.timestamp() if ts else 0
            self._files[path] = (size + end, state)

        tin = tout = 0
        for _, state in self._files.values():
            last, base = state["last"], state["base"] or {}
            if not last:
                continue
            tin += (last.get("input_tokens", 0) - last.get("cached_input_tokens", 0)) - (
                base.get("input_tokens", 0) - base.get("cached_input_tokens", 0))
            tout += last.get("output_tokens", 0) - base.get("output_tokens", 0)
        self.tok_in, self.tok_out = tin, tout
        self.error = "" if self.five.pct is not None else "no data"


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

class Renderer:
    M = 16
    TILE_H = (HEIGHT - 16 * 3) // 2

    def __init__(self, sysstats: SystemStats, claude: ClaudeUsage, codex: CodexUsage) -> None:
        self.s, self.claude, self.codex = sysstats, claude, codex
        self.host = socket.gethostname()

    def render(self) -> Image.Image:
        img = Image.new("RGB", (WIDTH, HEIGHT), BG)
        d = ImageDraw.Draw(img)
        M, TH = self.M, self.TILE_H

        self.clock(d, (M, M, CLOCK_X1, HEIGHT - M))

        s, g = self.s, self.s.gpu_info
        x0, tw = CLOCK_X1 + M, (AI_X0 - CLOCK_X1 - 4 * M) // 3
        cols = [x0 + i * (tw + M) for i in range(3)]
        rows = [M, M * 2 + TH]

        self.tile(d, (cols[0], rows[0], cols[0] + tw, rows[0] + TH), "CPU", C_CPU,
                  f"{s.cpu[-1]:.0f}", "%", [f"{s.cores}C / {s.threads}T", f"peak {s.cpu_top:.0f}%"],
                  s.cpu, 100, s.cpu[-1])
        if g:
            gpu_sub = [f"{g['temp']}°C · {g['power']:.0f}W"]
            if "fan" in g:
                gpu_sub.append(f"fan {g['fan']}%")
            self.tile(d, (cols[1], rows[0], cols[1] + tw, rows[0] + TH), "GPU", C_GPU,
                      f"{g['util']}", "%", gpu_sub, s.gpu, 100, g["util"])
        else:
            self.tile(d, (cols[1], rows[0], cols[1] + tw, rows[0] + TH), "GPU", C_GPU,
                      "-", "", ["NVML unavailable"], s.gpu, 100, 0)
        self.tile(d, (cols[2], rows[0], cols[2] + tw, rows[0] + TH), "MEMORY", C_RAM,
                  f"{s.ram[-1]:.0f}", "%", [f"{s.ram_used:.1f} / {s.ram_total:.0f} GB"],
                  s.ram, 100, s.ram[-1])
        self.tile(d, (cols[0], rows[1], cols[0] + tw, rows[1] + TH), "NETWORK", C_NET,
                  fmt_rate(s.net_down), "/s", [f"up {fmt_rate(s.net_up)}/s"],
                  s.net, None, 0)
        self.tile(d, (cols[1], rows[1], cols[1] + tw, rows[1] + TH), "DISK", C_DISK,
                  fmt_rate(s.disk_read + s.disk_write), "/s",
                  [f"R {fmt_rate(s.disk_read)}  W {fmt_rate(s.disk_write)}", f"C: {s.disk_c:.0f}%"],
                  s.disk, None, 0)
        if g:
            vp = g["mem_used"] / g["mem_total"] * 100
            self.tile(d, (cols[2], rows[1], cols[2] + tw, rows[1] + TH), "VRAM", C_VRAM,
                      f"{vp:.0f}", "%", [f"{g['mem_used']:.1f} / {g['mem_total']:.0f} GB"],
                      s.vram, 100, vp)

        ax = AI_X0
        self.ai_card(d, (ax, rows[0], WIDTH - M, rows[0] + TH), "Claude", C_CLAUDE, self.claude)
        self.ai_card(d, (ax, rows[1], WIDTH - M, rows[1] + TH), "Codex", C_CODEX, self.codex)
        return img

    def card(self, d: ImageDraw.ImageDraw, box) -> None:
        d.rounded_rectangle(box, radius=20, fill=CARD)

    def clock(self, d: ImageDraw.ImageDraw, box) -> None:
        self.card(d, box)
        x0, y0, x1, y1 = box
        cx = (x0 + x1) // 2
        now = datetime.now()
        d.text((cx, y0 + 40), now.strftime("%a, %b %d").upper(), font=F_LABEL, fill=MUTED, anchor="mt")
        d.text((cx, y0 + 175), now.strftime("%H:%M"), font=F_NUM_L.font_variant(size=96), fill=TEXT, anchor="mm")
        d.text((cx, y0 + 265), now.strftime("%S"), font=F_NUM_M, fill=DIM, anchor="mm")
        up = int(time.time() - psutil.boot_time())
        days, rem = divmod(up, 86400)
        up_s = f"{days}d {rem // 3600}h" if days else f"{rem // 3600}h {rem % 3600 // 60}m"
        d.line((x0 + 30, y1 - 100, x1 - 30, y1 - 100), fill=TRACK, width=2)
        d.text((cx, y1 - 70), self.host, font=F_LABEL, fill=TEXT, anchor="mm")
        d.text((cx, y1 - 38), f"uptime {up_s}", font=F_SMALL, fill=MUTED, anchor="mm")

    def tile(self, d, box, label, color, value, unit, subs, hist, hmax, pct) -> None:
        self.card(d, box)
        x0, y0, x1, y1 = box
        p = 20
        d.ellipse((x0 + p, y0 + p + 6, x0 + p + 10, y0 + p + 16), fill=color)
        d.text((x0 + p + 18, y0 + p), label, font=F_LABEL, fill=MUTED)
        vcol = level_color(pct, TEXT) if hmax else TEXT
        d.text((x0 + p, y0 + 50), value, font=F_NUM_L, fill=vcol)
        vw = d.textlength(value, font=F_NUM_L)
        d.text((x0 + p + vw + 6, y0 + 84), unit, font=F_NUM_S, fill=MUTED)
        if subs:
            d.text((x0 + p, y0 + 128), subs[0], font=F_SMALL, fill=TEXT, anchor="lm")
        if len(subs) > 1:
            d.text((x1 - p, y0 + 128), subs[1], font=F_SMALL, fill=MUTED, anchor="rm")
        self.spark(d, (x0 + p, y0 + 150, x1 - p, y1 - 14), hist, hmax, color)

    def spark(self, d, box, hist, hmax, color) -> None:
        x0, y0, x1, y1 = box
        vals = list(hist)
        top = hmax or max(max(vals), 1.0) * 1.15
        n = len(vals)
        step = (x1 - x0) / (n - 1)
        pts = [(x0 + i * step, y1 - min(v / top, 1.0) * (y1 - y0)) for i, v in enumerate(vals)]
        d.polygon([(x0, y1)] + pts + [(x1, y1)], fill=mix(CARD, color, 0.18))
        d.line(pts, fill=color, width=3, joint="curve")

    def ai_card(self, d, box, name, color, u) -> None:
        self.card(d, box)
        x0, y0, x1, y1 = box
        p = 24
        d.rounded_rectangle((x0, y0 + 20, x0 + 6, y1 - 20), radius=3, fill=color)
        d.text((x0 + p + 4, y0 + 14), name, font=F_TITLE, fill=TEXT)
        nw = d.textlength(name, font=F_TITLE)
        if u.plan:
            tx = x0 + p + 4 + nw + 14
            pw = d.textlength(u.plan, font=F_SMALL) + 20
            d.rounded_rectangle((tx, y0 + 24, tx + pw, y0 + 52), radius=14, fill=mix(CARD, color, 0.25))
            d.text((tx + pw / 2, y0 + 38), u.plan, font=F_SMALL, fill=color, anchor="mm")
        right = f"today  in {fmt_tokens(u.tok_in)}  ·  out {fmt_tokens(u.tok_out)}"
        d.text((x1 - p, y0 + 38), right, font=F_SMALL, fill=MUTED, anchor="rm")
        if u.error:
            d.text((x1 - p, y0 + 64), u.error, font=F_SMALL, fill=AMBER, anchor="rm")

        for i, (label, win) in enumerate((("5H", u.five), ("WEEK", u.week))):
            ry = y0 + 92 + i * 58
            self.usage_row(d, x0 + p + 4, x1 - p, ry, label, win, color)

    def usage_row(self, d, x0, x1, y, label, win: UsageWindow, color) -> None:
        pct = win.current()
        d.text((x0, y + 14), label, font=F_LABEL, fill=MUTED, anchor="lm")
        bx0, bx1 = x0 + 78, x1 - 220
        d.rounded_rectangle((bx0, y, bx1, y + 28), radius=14, fill=TRACK)
        if pct is not None:
            w = (bx1 - bx0) * min(max(pct, 0), 100) / 100
            if w > 0:
                d.rounded_rectangle((bx0, y, bx0 + max(w, 28), y + 28), radius=14, fill=level_color(pct, color))
            d.text((bx1 + 20, y + 14), f"{pct:.0f}%", font=F_NUM_M, fill=level_color(pct, TEXT), anchor="lm")
        else:
            d.text((bx1 + 20, y + 14), "--", font=F_NUM_M, fill=DIM, anchor="lm")
        d.text((x1, y + 14), fmt_remaining(win.reset), font=F_NUM_S, fill=MUTED, anchor="rm")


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
        time.sleep(1)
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
