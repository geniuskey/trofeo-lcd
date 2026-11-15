"""PC status + Claude / Codex usage dashboard for the Trofeo Vision 9.16 LCD."""

import argparse
import base64
import json
import re
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

import psutil

from layouts import LAYOUTS
from lcd import LcdError, TrofeoLcd

HOME = Path.home()
CLAUDE_DIR = HOME / ".claude"
CODEX_DIR = HOME / ".codex"
HISTORY = 300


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
        self.ram: deque[float] = deque(maxlen=HISTORY)
        self.vram: deque[float] = deque(maxlen=HISTORY)
        self.net_down: deque[float] = deque(maxlen=HISTORY)
        self.net_up: deque[float] = deque(maxlen=HISTORY)
        self.disk_read: deque[float] = deque(maxlen=HISTORY)
        self.disk_write: deque[float] = deque(maxlen=HISTORY)
        self.cores: list[float] = []
        self.physical = psutil.cpu_count(logical=False) or 0
        self.boot = psutil.boot_time()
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
        self.ram.append(vm.percent)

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


# ---------------------------------------------------------------- main

SETTINGS = Path(__file__).with_name("settings.json")


def parse_layouts(value) -> list[str]:
    names = [n.strip() for n in (value if isinstance(value, list) else str(value).split(",")) if n.strip()]
    if "all" in names:
        return list(LAYOUTS)
    for n in names:
        if n not in LAYOUTS:
            print(f"[layout] unknown layout: {n}")
    return [n for n in names if n in LAYOUTS] or ["cards"]


def load_selection(args) -> tuple[list[str], float]:
    """--layout / --cycle win over settings.json, which is re-read whenever it changes."""
    try:
        cfg = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    cfg = cfg if isinstance(cfg, dict) else {}
    try:
        cycle = max(float(args.cycle or cfg.get("cycle") or 20), 1.0)
    except (TypeError, ValueError):
        cycle = 20.0
    return parse_layouts(args.layout or cfg.get("layout") or "cards"), cycle


SETTINGS = Path(__file__).with_name("settings.json")


def pick_layouts(value) -> list[str]:
    names = value if isinstance(value, list) else str(value).split(",")
    names = [n.strip() for n in names if n.strip()]
    if names == ["all"]:
        return list(LAYOUTS)
    for n in names:
        if n not in LAYOUTS:
            print(f"[layout] unknown: {n} (available: {', '.join(LAYOUTS)})")
    return [n for n in names if n in LAYOUTS] or ["cards"]


def load_settings() -> tuple[list[str], float]:
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return pick_layouts(data.get("layout", "cards")), float(data.get("cycle", 20))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--layout", help=f"comma-separated layouts ({', '.join(LAYOUTS)}) or all; overrides settings.json")
    ap.add_argument("--cycle", type=float, help="seconds per layout when several are selected")
    ap.add_argument("--preview", help="render one frame per selected layout to a PNG file and exit")
    ap.add_argument("--no-rotate", action="store_true", help="do not rotate the picture 180 degrees")
    ap.add_argument("--interval", type=float, default=1.0, help="seconds between frames (default: 1; longer gaps may blank the panel)")
    ap.add_argument("--api-interval", type=int, default=120, help="seconds between Claude usage API calls")
    ap.add_argument("--quality", type=int, default=88)
    args = ap.parse_args()

    stats, claude, codex = SystemStats(), ClaudeUsage(), CodexUsage()
    renderers = {name: cls(stats, claude, codex) for name, cls in LAYOUTS.items()}
    names, cycle = load_settings()
    if args.layout:
        names = pick_layouts(args.layout)
    if args.cycle:
        cycle = args.cycle

    if args.preview:
        claude.fetch_limits()
        claude.scan_tokens()
        codex.scan()
        for _ in range(3):
            time.sleep(0.5)
            stats.update()
        out = Path(args.preview)
        for name in names:
            path = out if len(names) == 1 else out.with_name(f"{out.stem}-{name}{out.suffix}")
            renderers[name].render().save(path)
        return

    UsagePoller(claude, codex, args.api_interval).start()
    lcd = None
    mtime = None
    while True:
        t0 = time.monotonic()
        if not args.layout:
            try:
                m = SETTINGS.stat().st_mtime
            except OSError:
                m = None
            if m != mtime:
                mtime = m
                names, cycle = load_settings()
                if args.cycle:
                    cycle = args.cycle
        name = names[int(time.time() // max(cycle, 1)) % len(names)]
        stats.update()
        try:
            if lcd is None:
                lcd = TrofeoLcd()
                print("LCD connected")
            lcd.send_image(renderers[name].render(), quality=args.quality, rotate_180=not args.no_rotate)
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
