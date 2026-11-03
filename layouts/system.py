"""Hardware focus: CPU, GPU, memory and I/O with five-minute history, plus a small clock."""

import time
from datetime import datetime

from lcd import HEIGHT, WIDTH

from .base import (
    C_CPU, C_DISK, C_DRIVE, C_GPU, C_NET, C_RAM, CARD, DIM, G, GRID, I_CPU, I_DISK, I_GPU, I_NET, I_POWER,
    I_RAM, I_TEMP, I_WARN, M, MUTED, P, TEXT, TRACK, Canvas, Renderer, fmt_rate, fmt_span, icon, level, mix,
    num, tw, ui,
)

SPAN = 300
I_FAN, I_UP, I_DOWN = chr(0xE7AD), chr(0xE898), chr(0xE896)


class System(Renderer):
    WIDTHS = (590, 560, 356)

    def __init__(self, *args) -> None:
        super().__init__(*args)
        io_w = WIDTH - 2 * M - 3 * G - sum(self.WIDTHS)
        self.boxes, x = [], M
        for w in (*self.WIDTHS, io_w):
            self.boxes.append((x, M, x + w, HEIGHT - M))
            x += w + G

    def draw(self, c: Canvas) -> None:
        cpu, gpu, mem, io = self.boxes
        self.cpu(c, cpu)
        self.gpu(c, gpu)
        self.memory(c, mem)
        self.io(c, io)

    def history(self, c: Canvas, box, hist, color) -> None:
        x0, y0, x1, y1 = box
        step = (x1 - x0) / (SPAN - 1)
        f = ui(19, "Regular")
        for m in range(1, 5):
            x = x1 - m * 60 * step
            c.line([(x, y0), (x, y1)], GRID, 1)
            c.text((x, y1 + 16), f"-{m}m", f, DIM, "mm")
        c.text((x0, y1 + 16), "5 min", f, DIM, "lm")
        c.text((x1, y1 + 16), "now", f, DIM, "rm")
        self.chart(c, box, hist, 100, color, span=SPAN)

    def summary(self, c: Canvas, x: float, y: float, hist) -> None:
        if not hist:
            return
        vals = list(hist)
        fl, fv = ui(19, "Semibold Text"), num(26)
        for tag, v in (("AVG", sum(vals) / len(vals)), ("PEAK", max(vals))):
            c.text((x, y), tag, fl, DIM, "ls", track=2)
            x += tw(tag, fl, track=2) + 10
            s = f"{v:.0f}%"
            c.text((x, y), s, fv, MUTED, "ls", tnum=True)
            x += tw(s, fv, True) + 28

    def cpu(self, c: Canvas, box) -> None:
        s = self.s
        x0, y0, x1, y1 = box
        self.card(c, box)
        n = len(s.cores)
        note = s.cpu_name or (f"{n} threads" if n else "")
        self.label(c, x0 + P, x1 - P, y0 + 34, "CPU", I_CPU, C_CPU, note)
        self.value(c, x0 + P, y0 + 136, f"{s.cpu[-1]:.0f}" if s.cpu else "—", "%", 100, TEXT if s.cpu else DIM)
        self.cores(c, (x0 + P + 250, y0 + 68, x1 - P, y0 + 134))
        self.summary(c, x0 + P, y0 + 180, s.cpu)
        if n:
            fc = ui(19, "Regular")
            txt = f"{s.physical} cores · {n} threads" if s.physical and s.physical != n else f"{n} threads"
            c.text((x1 - P, y0 + 180), txt, fc, DIM, "rs")
        self.history(c, (x0 + P, y0 + 204, x1 - P, y1 - P - 30), s.cpu, C_CPU)

    def cores(self, c: Canvas, box) -> None:
        x0, y0, x1, y1 = box
        cores = self.s.cores or []
        n = len(cores)
        if not n:
            return
        paired = self.s.physical * 2 == n
        gin, gout = ((2, 7) if paired else (4, 4)) if n <= 40 else (1, 2 if paired else 1)
        gaps = (n // 2) * gin + (n // 2 - 1) * gout if paired else (n - 1) * gin
        w = min((x1 - x0 - gaps) / n, 24)
        x = x1 - (w * n + gaps)
        for i, v in enumerate(cores):
            c.rect((x, y0, x + w, y1), 2.5, fill=TRACK)
            h = (y1 - y0) * min(max(v, 0), 100) / 100
            if h >= 1:
                c.rect((x, y1 - max(h, 4), x + w, y1), 2.5, fill=mix(C_CPU, TEXT, v / 250))
            x += w + (gin if not paired or i % 2 == 0 else gout)

    def stat(self, c: Canvas, x0: float, x1: float, y: float, glyph: str, name: str, val: str, unit: str,
             color=TEXT) -> None:
        fv, fu = num(34), num(20, "Regular")
        c.text((x0, y - 12), glyph, icon(22), color if color != TEXT else MUTED, "lm")
        c.text((x0 + 32, y - 12), name, ui(19, "Semibold Text"), DIM, "lm", track=2)
        c.text((x1 - tw(unit, fu) - 5, y), val, fv, color, "rs", tnum=True)
        c.text((x1, y), unit, fu, MUTED, "rs")

    def gpu(self, c: Canvas, box) -> None:
        s, g = self.s, self.s.gpu_info
        x0, y0, x1, y1 = box
        self.card(c, box)
        self.label(c, x0 + P, x1 - P, y0 + 34, "GPU", I_GPU, C_GPU, s.gpu_name)
        if not g:
            self.value(c, x0 + P, y0 + 136, "—", "", 100, DIM)
            c.text((x0 + P, y0 + 180), "NVML unavailable", ui(22, "Regular"), DIM, "ls")
            self.history(c, (x0 + P, y0 + 204, x1 - P, y1 - P - 30), [], C_GPU)
            return
        self.value(c, x0 + P, y0 + 136, f"{g['util']}", "%", 100)
        stats = [(I_TEMP, "TEMP", f"{g['temp']}", "°C", level(g["temp"], TEXT, 80, 88)),
                 (I_POWER, "POWER", f"{g['power']:.0f}", "W", TEXT)]
        if "fan" in g:
            stats.append((I_FAN, "FAN", f"{g['fan']}", "%", TEXT))
        for i, (glyph, name, v, u, col) in enumerate(stats):
            self.stat(c, x1 - P - 210, x1 - P, y0 + 92 + i * 44, glyph, name, v, u, col)
        self.summary(c, x0 + P, y0 + 180, s.gpu)
        self.history(c, (x0 + P, y0 + 204, x1 - P, y1 - P - 30), s.gpu, C_GPU)

    def memory(self, c: Canvas, box) -> None:
        s, g = self.s, self.s.gpu_info
        x0, y0, x1, y1 = box
        self.card(c, box)
        mx = (x0 + x1) / 2
        cols = [(x0 + P, mx - 12, "RAM", I_RAM, C_RAM, s.ram_pct, s.ram_used, s.ram_total)]
        if g:
            cols.append((mx + 12, x1 - P, "VRAM", I_GPU, C_GPU, g["mem_used"] / g["mem_total"] * 100,
                         g["mem_used"], g["mem_total"]))
        else:
            self.label(c, mx + 12, x1 - P, y0 + 34, "VRAM", I_GPU, DIM)
            self.value(c, mx + 12, y0 + 112, "—", "", 64, DIM)
        fg = num(22, "Regular")
        for cx0, cx1, name, glyph, color, pct, used, total in cols:
            self.label(c, cx0, cx1, y0 + 34, name, glyph, color)
            self.value(c, cx0, y0 + 112, f"{pct:.0f}", "%", 64, level(pct, TEXT, 85, 95) if total else DIM)
            c.text((cx0, y0 + 144), f"{used:.1f} / {total:.0f} GB", fg, MUTED, "ls")
            self.bar(c, (cx0, y0 + 158, cx1, y0 + 168), pct, level(pct, color, 85, 95))

        cb = (x0 + P, y0 + 190, x1 - P, y0 + 262)
        self.chart(c, cb, s.ram, 100, C_RAM, span=SPAN)
        vram = list(s.vram)[-SPAN:] if g else []
        if len(vram) >= 2:
            step = (cb[2] - cb[0]) / (SPAN - 1)
            pts = [(cb[2] - (len(vram) - 1 - i) * step, cb[3] - min(v, 100) / 100 * (cb[3] - cb[1]))
                   for i, v in enumerate(vram)]
            c.line(pts, C_GPU, 2.4)
            c.circle(*pts[-1], 4.5, C_GPU)

        drives = s.drives[:8]
        if not drives:
            return
        dy0, dy1 = y0 + 316, y1 - 44
        worst = max(drives, key=lambda d: d[1])
        fl = ui(19, "Semibold Text")
        if worst[1] >= 90:
            wcol = level(worst[1], C_DRIVE, 90, 95)
            c.text((x0 + P, dy0 - 22), I_WARN, icon(20), wcol, "lm")
            c.text((x0 + P + 28, dy0 - 22), f"{worst[0]}: {fmt_free(worst[2])} free", fl, wcol, "lm")
        else:
            c.text((x0 + P, dy0 - 22), "DRIVES", fl, MUTED, "lm", track=2.2)
            c.text((x1 - P, dy0 - 22), f"{fmt_free(sum(d[2] for d in drives))} free", ui(19, "Regular"), DIM, "rm")
        n, gap = len(drives), 8
        w = min((x1 - x0 - 2 * P - gap * (n - 1)) / n, 64)
        for i, (name, pct, _) in enumerate(drives):
            bx = x0 + P + i * (w + gap)
            col = level(pct, C_DRIVE, 90, 95)
            c.rect((bx, dy0, bx + w, dy1), 4, fill=TRACK)
            c.rect((bx, dy1 - (dy1 - dy0) * min(pct, 100) / 100, bx + w, dy1), 4, fill=col)
            c.text((bx + w / 2, dy1 + 22), name, ui(19, "Semibold Text"), MUTED if pct < 90 else col, "mm")

    def io(self, c: Canvas, box) -> None:
        s = self.s
        x0, y0, x1, y1 = box
        self.card(c, box)
        now = datetime.now()
        c.text((x0 + P, y0 + 66), now.strftime("%H:%M"), num(58), TEXT, "ls", tnum=True)
        fr = ui(20, "Regular")
        c.text((x1 - P, y0 + 32), now.strftime("%a %b %d").upper(), ui(20, "Semibold Text"), MUTED, "rm", track=1.5)
        c.text((x1 - P, y0 + 58), f"up {fmt_span(time.time() - s.boot)}", fr, DIM, "rm")
        c.line([(x0 + P, y0 + 86), (x1 - P, y0 + 86)], GRID, 1)

        fv, fu, fi = num(32), num(19, "Regular"), icon(20)
        h = (y1 - y0 - 86 - P + 6) / 2
        for i, (title, glyph, color, a, b, tags) in enumerate((
            ("NETWORK", I_NET, C_NET, s.net_down, s.net_up, (I_DOWN, I_UP)),
            ("DISK", I_DISK, C_DISK, s.disk_read, s.disk_write, ("R", "W")),
        )):
            top = y0 + 86 + i * h
            self.label(c, x0 + P, x1 - P, top + 28, title, glyph, color)
            lower = mix(color, CARD, 0.4)
            cw = (x1 - x0 - 2 * P) / 2
            for k, (hist, tag, tcol, vcol) in enumerate(((a, tags[0], color, TEXT), (b, tags[1], lower, MUTED))):
                cx = x0 + P + k * cw
                v, unit = fmt_rate(hist[-1] if hist else 0)
                if len(tag) == 1 and tag.isalpha():
                    c.text((cx, top + 68), tag, ui(19, "Bold Text"), tcol, "ls")
                else:
                    c.text((cx, top + 60), tag, fi, tcol, "lm")
                vx = cx + 26
                c.text((vx, top + 70), v, fv, vcol, "ls", tnum=True)
                c.text((vx + tw(v, fv, True) + 5, top + 70), unit, fu, DIM, "ls")
            self.mirror(c, (x0 + P, top + 82, x1 - P, top + h - 12), a, b, color, lower, 64 * 1024, span=SPAN)


def fmt_free(gb: float) -> str:
    if gb >= 1000:
        return f"{gb / 1024:.1f} TB"
    return f"{gb:.1f} GB" if gb < 10 else f"{gb:.0f} GB"
