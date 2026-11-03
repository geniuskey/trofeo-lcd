"""Render every layout with realistic demo data for the docs and README.

    uv run docs/screenshots.py
"""

import math
import random
import sys
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import dashboard  # noqa: E402
import layouts.ai, layouts.base, layouts.cards, layouts.classic, layouts.system  # noqa: E401, E402
from layouts import LAYOUTS  # noqa: E402

OUT = Path(__file__).parent / "assets"
NOW = datetime.now().astimezone().replace(hour=16, minute=42, second=0, microsecond=0)


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


for mod in (dashboard, layouts.ai, layouts.base, layouts.cards, layouts.classic, layouts.system):
    mod.datetime = FixedDatetime

rng = random.Random(7)
N = dashboard.HISTORY


def series(base, swing, spikes=(), noise=3.0, lo=0.0, hi=100.0):
    out = deque(maxlen=N)
    for i in range(N):
        v = base + swing * math.sin(i / 23) + swing * 0.5 * math.sin(i / 7 + 1)
        for start, length, height in spikes:
            if start <= i < start + length:
                v += height * math.sin(math.pi * (i - start) / length)
        out.append(min(max(v + rng.gauss(0, noise), lo), hi))
    return out


def bursts(base, events, noise):
    out = deque(maxlen=N)
    for i in range(N):
        v = base * (1 + rng.random())
        for start, length, height in events:
            if start <= i < start + length:
                v += height * math.sin(math.pi * (i - start) / length) ** 0.5 * (0.7 + 0.3 * rng.random())
        out.append(max(v + rng.gauss(0, noise), 0.0))
    return out


def window(length, pct, elapsed, label="", severity=""):
    w = dashboard.UsageWindow(length, label)
    w.pct, w.severity = pct, severity
    w.reset = (NOW + timedelta(seconds=length * (1 - elapsed))).astimezone(timezone.utc)
    return w


def hourly(peak, active):
    return [int(peak * f * (0.7 + 0.6 * rng.random())) if h <= NOW.hour else 0 for h, f in enumerate(active)]


s = dashboard.SystemStats()
s.cpu_name, s.gpu_name = "Ryzen 7 7800X3D", "RTX 4070 SUPER"
s.physical = 8
s.boot = time.time() - (3 * 86400 + 5 * 3600 + 17 * 60)
s.cpu = series(34, 8, spikes=((180, 70, 45),))
s.cores = [min(max(s.cpu[-1] + rng.gauss(0, 14), 3), 100) for _ in range(16)]
s.gpu = series(62, 10, spikes=((40, 90, 25),))
s.ram = series(58, 1.5, noise=0.4)
s.vram = series(51, 2, noise=0.5)
s.ram_pct, s.ram_used, s.ram_total = s.ram[-1], 32 * s.ram[-1] / 100, 32.0
s.gpu_info = {"util": round(s.gpu[-1]), "temp": 64, "power": 187, "fan": 48,
              "mem_used": 12 * s.vram[-1] / 100, "mem_total": 12.0}
s.drives = [("C", 62.0, 351.0), ("D", 41.0, 1100.0), ("E", 78.0, 410.0), ("F", 23.0, 1450.0)]
s.net_down = bursts(120e3, ((60, 40, 38e6), (230, 25, 12e6)), 40e3)
s.net_up = bursts(40e3, ((150, 30, 4e6),), 15e3)
s.disk_read = bursts(300e3, ((60, 45, 180e6),), 100e3)
s.disk_write = bursts(500e3, ((100, 20, 90e6), (240, 15, 60e6)), 200e3)

work = [0] * 9 + [0.4, 0.9, 1.0, 0.5, 0.3, 0.8, 1.0, 0.9] + [0] * 7
claude = dashboard.ClaudeUsage()
claude.plan, claude.updated = "Max 5x", time.time() - 20
claude.five = window(5 * 3600, 68, 0.46)
claude.week = window(7 * 86400, 54, 0.61)
claude.scoped = [window(7 * 86400, 31, 0.61, "Opus")]
claude.hourly_in, claude.hourly_out = hourly(900_000, work), hourly(140_000, work)

codex = dashboard.CodexUsage()
codex.plan, codex.updated = "Plus", time.time() - 240
codex.five = window(5 * 3600, 23, 0.32)
codex.week = window(7 * 86400, 41, 0.55)
codex.hourly_in, codex.hourly_out = hourly(420_000, work), hourly(60_000, work)

OUT.mkdir(exist_ok=True)
for name, cls in LAYOUTS.items():
    r = cls(s, claude, codex)
    r.host = "WORKSTATION"
    r.render().save(OUT / f"preview-{name}.png")
    print(f"saved preview-{name}.png")
