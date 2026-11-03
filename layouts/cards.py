"""Overview: clock, CPU, GPU, memory, I/O, Claude and Codex as seven cards."""

import time
from datetime import datetime

from lcd import HEIGHT, WIDTH

from .base import (
    C_CLAUDE, C_CODEX, C_CPU, C_DISK, C_DRIVE, C_GPU, C_NET, C_RAM, CARD, DIM, G, GRID, I_CPU, I_DISK, I_GPU,
    I_NET, I_POWER, I_RAM, I_TEMP, I_WARN, M, MUTED, P, TEXT, TRACK, Canvas, Renderer, fmt_rate, fmt_span,
    fmt_tokens, icon, level, mix, num, tw, ui,
)


class Cards(Renderer):
    WIDTHS = (232, 224, 224, 224, 246)

    def __init__(self, *args) -> None:
        super().__init__(*args)
        ai_w = (WIDTH - 2 * M - 6 * G - sum(self.WIDTHS)) // 2
        self.boxes, x = [], M
        for w in (*self.WIDTHS, ai_w, ai_w):
            self.boxes.append((x, M, x + w, HEIGHT - M))
            x += w + G

    def draw(self, c: Canvas) -> None:
        clock, cpu, gpu, mem, io, claude, codex = self.boxes
        self.clock(c, clock)
        self.cpu(c, cpu)
        self.gpu(c, gpu)
        self.memory(c, mem)
        self.io(c, io)
        self.ai(c, claude, "Claude", C_CLAUDE, self.claude)
        self.ai(c, codex, "Codex", C_CODEX, self.codex)

    def clock(self, c: Canvas, box) -> None:
        x0, y0, x1, y1 = box
        cx = (x0 + x1) / 2
        now = datetime.now()
        c.text((cx, y0 + 152), now.strftime("%H"), num(150, "SemiBold"), TEXT, "ms", tnum=True)
        c.text((cx, y0 + 282), now.strftime("%M"), num(150, "Light"), TEXT, "ms", tnum=True)
        sx0, sx1, sy = x0 + 34, x1 - 34, y0 + 306
        c.rect((sx0, sy - 1.5, sx1, sy + 1.5), 1.5, fill=TRACK)
        c.rect((sx0, sy - 1.5, sx0 + (sx1 - sx0) * now.second / 59, sy + 1.5), 1.5, fill=MUTED)
        c.text((cx, y0 + 344), now.strftime("%a  %b %d").upper(), ui(22, "Semibold Text"), TEXT, "mm", track=2)
        c.text((cx, y1 - 52), self.host, ui(20, "Regular"), MUTED, "mm")
        c.text((cx, y1 - 24), f"up {fmt_span(time.time() - self.s.boot)}", ui(20, "Regular"), DIM, "mm")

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
        self.hourly(c, (x0 + P, fy - 12, x1 - P - tw(tok, fk) - 16, fy + 12), u, color)
