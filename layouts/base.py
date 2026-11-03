"""Shared drawing toolkit for dashboard layouts."""

import os
import socket
import time
from datetime import datetime
from functools import cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

from lcd import HEIGHT, WIDTH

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

I_CPU, I_GPU, I_RAM, I_NET, I_DISK = "\ueea1", "\uf211", "\ue964", "\ue774", "\ueda2"
I_TEMP, I_POWER, I_RESET, I_WARN = "\ue9ca", "\ue945", "\ue72c", "\ue7ba"

SS = 2
SPAN = 90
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
    if n >= 1e12:
        return f"{n / 1e12:.2f}T"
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


def usage_info(win, color):
    """(used %, elapsed fraction, seconds left, fill color, warning text) for a usage window."""
    pct, elapsed, left = win.state()
    fill, warn = color, None
    if pct is None:
        return pct, elapsed, left, fill, warn
    if pct >= 90 or win.severity == "critical":
        fill = CRIT
    elif win.severity == "warning" or (elapsed and pct >= 20 and pct > elapsed * 100 + 10):
        fill = WARN
    if round(pct) >= 100:
        warn = "limit reached"
    elif elapsed and elapsed >= 0.1 and pct > 0 and left:
        to_limit = (100 - pct) / (pct / (elapsed * win.length))
        if to_limit < left:
            warn = f"limit in ~{fmt_span(to_limit)}" if to_limit >= 60 else "limit reached"
    return pct, elapsed, left, fill, warn


def reset_at(win, left: float) -> str:
    reset = win.reset.astimezone()
    return reset.strftime("%H:%M") if left < 86400 else reset.strftime("%a %H:%M")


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

    def arc(self, box, start: float, end: float, fill, width: float) -> None:
        x0, y0, x1, y1 = (v * SS for v in box)
        self.d.arc((x0, y0, x1, y1), start, end, fill=fill, width=round(width * SS))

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
    """A dashboard layout. Subclasses implement draw() with the primitives below."""

    def __init__(self, stats, claude, codex) -> None:
        self.s, self.claude, self.codex = stats, claude, codex
        self.host = socket.gethostname()

    def render(self) -> Image.Image:
        c = Canvas()
        self.draw(c)
        return c.finish()

    def draw(self, c: Canvas) -> None:
        raise NotImplementedError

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

    def pace(self, c: Canvas, x0: float, x1: float, y0: float, y1: float, elapsed: float | None) -> None:
        if elapsed is None:
            return
        mx = x0 + (x1 - x0) * elapsed
        c.rect((mx - 3, y0 - 7, mx + 3, y1 + 7), 3, fill=CARD)
        c.rect((mx - 1.5, y0 - 5, mx + 1.5, y1 + 5), 1.5, fill=TEXT)

    def chart(self, c: Canvas, box, hist, top: float | None, color, span: int = SPAN) -> None:
        x0, y0, x1, y1 = box
        for frac in (0.25, 0.5, 0.75):
            y = y1 - (y1 - y0) * frac
            c.line([(x0, y), (x1, y)], GRID, 1)
        c.line([(x0, y1), (x1, y1)], TRACK, 1.5)
        vals = list(hist)[-span:]
        if len(vals) < 2:
            return
        top = top or max(max(vals) * 1.15, 1.0)
        step = (x1 - x0) / (span - 1)
        sx = x1 - (len(vals) - 1) * step
        pts = [(sx + i * step, y1 - min(v / top, 1.0) * (y1 - y0)) for i, v in enumerate(vals)]
        c.area(pts, y1, box, color, 0.42, 0.02)
        c.line(pts, color, 2.4)
        c.circle(*pts[-1], 4.5, color)

    def mirror(self, c: Canvas, box, upper, lower, cu, cl, floor: float, span: int = SPAN) -> None:
        x0, y0, x1, y1 = box
        mid = (y0 + y1) / 2
        c.line([(x0, mid), (x1, mid)], TRACK, 1.5)
        a, b = list(upper)[-span:], list(lower)[-span:]
        if len(a) < 2 or len(b) < 2:
            return
        top = max(max(a), max(b), floor) * 1.1
        step = (x1 - x0) / (span - 1)
        pa = [(x1 - (len(a) - 1 - i) * step, mid - min(v / top, 1.0) * (mid - y0)) for i, v in enumerate(a)]
        pb = [(x1 - (len(b) - 1 - i) * step, mid + min(v / top, 1.0) * (y1 - mid)) for i, v in enumerate(b)]
        c.area(pa, mid, (x0, y0, x1, mid), cu, 0.45, 0.04)
        c.area(pb, mid, (x0, mid, x1, y1), cl, 0.04, 0.45)
        c.line(pa, cu, 2)
        c.line(pb, cl, 2)

    def hourly(self, c: Canvas, box, u, color, gap: float = 2) -> None:
        x0, y0, x1, y1 = box
        hourly = [a + b for a, b in zip(u.hourly_in, u.hourly_out)]
        top = max(max(hourly), 1)
        w = (x1 - x0 - gap * 23) / 24
        hour = datetime.now().hour
        for h, v in enumerate(hourly):
            bx = x0 + h * (w + gap)
            if h > hour:
                c.rect((bx, y1 - 2, bx + w, y1), 1, fill=GRID)
                continue
            bh = max((y1 - y0) * v / top, 2)
            c.rect((bx, y1 - bh, bx + w, y1), 1.5, fill=color if h == hour else mix(color, CARD, 0.45))

    def window(self, c: Canvas, x0: float, x1: float, y: float, title: str, win, color) -> None:
        pct, elapsed, left, fill, warn = usage_info(win, color)
        c.text((x0, y + 14), title, ui(19, "Semibold Text"), MUTED, "lm", track=2.2)
        if pct is None:
            c.text((x1, y + 44), "—", num(58), DIM, "rs")
        else:
            self.value(c, x1, y + 46, f"{pct:.0f}", "%", 58, fill if fill != color else TEXT, "r")
        by0, by1 = y + 60, y + 78
        self.bar(c, (x0, by0, x1, by1), pct, fill)
        self.pace(c, x0, x1, by0, by1, elapsed)
        fr = ui(22, "Regular")
        if left is not None:
            c.text((x0, y + 101), I_RESET, icon(18), MUTED, "lm")
            c.text((x0 + 26, y + 100), fmt_span(left), fr, TEXT, "lm")
            c.text((x1, y + 100), warn or reset_at(win, left), fr, (CRIT if warn == "limit reached" else WARN) if warn else DIM, "rm")
        elif pct is not None:
            c.text((x0, y + 100), "idle · starts on next use", fr, DIM, "lm")

    def scoped(self, c: Canvas, x0: float, x1: float, y: float, win, color) -> None:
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
