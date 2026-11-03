"""AI usage focus: Claude and Codex limits with a small clock between them."""

from datetime import datetime

from lcd import HEIGHT, WIDTH

from .base import (
    C_CLAUDE, C_CODEX, CARD, CRIT, DIM, G, GRID, I_RESET, I_WARN, M, MUTED, P, TEXT, TRACK, WARN, Canvas,
    Renderer, fmt_span, fmt_tokens, icon, mix, num, reset_at, tw, ui, usage_info,
)

CLOCK_W = 196


class Ai(Renderer):
    def __init__(self, *args) -> None:
        super().__init__(*args)
        w = (WIDTH - 2 * M - 2 * G - CLOCK_W) // 2
        self.left = (M, M, M + w, HEIGHT - M)
        self.mid = (M + w + G, M, M + w + G + CLOCK_W, HEIGHT - M)
        self.right = (WIDTH - M - w, M, WIDTH - M, HEIGHT - M)

    def draw(self, c: Canvas) -> None:
        self.provider(c, self.left, "Claude", C_CLAUDE, self.claude)
        self.clock(c, self.mid)
        self.provider(c, self.right, "Codex", C_CODEX, self.codex)

    def clock(self, c: Canvas, box) -> None:
        x0, y0, x1, y1 = box
        cx = (x0 + x1) / 2
        now = datetime.now()
        self.card(c, box)
        c.text((cx, y0 + 138), now.strftime("%H"), num(112, "SemiBold"), TEXT, "ms", tnum=True)
        c.text((cx, y0 + 256), now.strftime("%M"), num(112, "Light"), TEXT, "ms", tnum=True)
        sx0, sx1, sy = x0 + 30, x1 - 30, y0 + 282
        c.rect((sx0, sy - 1.5, sx1, sy + 1.5), 1.5, fill=TRACK)
        c.rect((sx0, sy - 1.5, sx0 + (sx1 - sx0) * now.second / 59, sy + 1.5), 1.5, fill=MUTED)
        c.text((cx, y0 + 318), now.strftime("%a").upper(), ui(22, "Semibold Text"), TEXT, "mm", track=2)
        c.text((cx, y0 + 348), now.strftime("%b %d").upper(), ui(22, "Semibold Text"), MUTED, "mm", track=2)
        host, fh = self.host, ui(19, "Regular")
        while len(host) > 1 and tw(host, fh) > x1 - x0 - 24:
            host = host[:-1]
        c.text((cx, y1 - 30), host, fh, DIM, "mm")

    def provider(self, c: Canvas, box, name: str, color, u) -> None:
        x0, y0, x1, y1 = box
        self.card(c, box)
        self.header(c, x0 + P, x1 - P, y0 + 38, name, color, u)

        cw = (x1 - x0 - 2 * P - 44) / 2
        for i, (title, win) in enumerate((("5 HOUR", u.five), ("WEEK", u.week))):
            cx0 = x0 + P + i * (cw + 44)
            self.big_window(c, cx0, cx0 + cw, y0 + 84, title, win, color)
        c.line([(x0 + P + cw + 22, y0 + 80), (x0 + P + cw + 22, y0 + 240)], GRID, 1)

        cy = y0 + 280
        for win in u.scoped[:1]:
            self.scoped(c, x0 + P, x1 - P, cy, win, color)
            cy += 36
        fl = ui(19, "Semibold Text")
        c.text((x0 + P, cy), "TOKENS TODAY", fl, MUTED, "lm", track=2.2)
        c.line([(x0 + P + tw("TOKENS TODAY", fl, track=2.2) + 14, cy), (x1 - P, cy)], GRID, 1)
        self.activity(c, (x0 + P, cy + 16, x1 - P, y1 - 16), u, color)

    def header(self, c: Canvas, x0: float, x1: float, y: float, name: str, color, u) -> None:
        c.rect((x0, y - 14, x0 + 6, y + 14), 3, fill=color)
        fn, fp, fs = ui(34, "Semibold Display"), ui(19, "Semibold Text"), ui(22, "Regular")
        c.text((x0 + 18, y), name, fn, TEXT, "lm")
        status, scol = self.status(u)
        sx = x1 - (tw(status, fs) + 24 if status else 0)
        tx, plan = x0 + 18 + tw(name, fn) + 16, u.plan.upper()
        pw = tw(plan, fp, track=1.5) + 26
        if plan and tx + pw <= sx - 16:
            c.rect((tx, y - 16, tx + pw, y + 16), 16, fill=mix(CARD, color, 0.22))
            c.text((tx + pw / 2, y + 1), plan, fp, color, "mm", track=1.5)
        if status:
            c.text((x1, y + 1), status, fs, scol, "rm")
            c.circle(x1 - tw(status, fs) - 13, y + 1, 5, scol)

    def big_window(self, c: Canvas, x0: float, x1: float, y: float, title: str, win, color) -> None:
        pct, elapsed, left, fill, warn = usage_info(win, color)
        fl, fr = ui(19, "Semibold Text"), ui(22, "Regular")
        c.text((x0, y), title, fl, MUTED, "lm", track=2.2)
        if left is not None:
            at = reset_at(win, left)
            c.text((x1, y), at, fr, DIM, "rm")
            c.text((x1 - tw(at, fr) - 8, y), I_RESET, icon(18), DIM, "rm")

        base = y + 96
        if pct is None:
            c.text((x0, base), "—", num(104), DIM, "ls")
        else:
            self.value(c, x0, base, f"{pct:.0f}", "%", 104, TEXT if fill == color else fill)
            if left is not None:
                self.value(c, x1, base, fmt_span(left), "", 40, TEXT, "r")
                c.text((x1, base - 52), "RESETS IN", ui(19, "Semibold Text"), DIM, "rs", track=1.5)

        by0, by1 = y + 113, y + 131
        self.bar(c, (x0, by0, x1, by1), pct, fill)
        self.pace(c, x0, x1, by0, by1, elapsed)

        ny = y + 154
        if warn:
            wcol = CRIT if warn == "limit reached" else WARN
            c.text((x0, ny), I_WARN, icon(20), wcol, "lm")
            c.text((x0 + 30, ny), warn, ui(22, "Semibold Text"), wcol, "lm")
        elif pct is None:
            c.text((x0, ny), "no data", fr, DIM, "lm")
        elif left is None:
            c.text((x0, ny), "idle · starts on next use", fr, DIM, "lm")
        elif elapsed is not None:
            c.text((x0, ny), f"{elapsed * 100:.0f}% of window elapsed", fr, DIM, "lm")

    def activity(self, c: Canvas, box, u, color) -> None:
        x0, y0, x1, y1 = box
        fu = ui(19, "Semibold Text")
        cin, cout = mix(color, CARD, 0.5), color
        tx = x1 - 196
        ty0 = y0
        rh = (y1 - ty0) / 2
        rows = (("IN", u.tok_in, cin), ("OUT", u.tok_out, cout))
        for i, (tag, n, col) in enumerate(rows):
            ry = ty0 + rh * (i + 0.5)
            c.rect((tx, ry - 9, tx + 6, ry + 9), 3, fill=col)
            c.text((tx + 16, ry), tag, fu, MUTED, "lm", track=1.5)
            val = fmt_tokens(n)
            size = 36
            while size > 24 and tw(val, num(size), True) > x1 - tx - 78:
                size -= 2
            c.text((x1, ry + 13), val, num(size), TEXT, "rs", tnum=True)

        cx1 = tx - 28
        gy0, gy1 = y0 + 4, y1 - 26
        gap = 4
        w = (cx1 - x0 - gap * 23) / 24
        tot = [a + b for a, b in zip(u.hourly_in, u.hourly_out)]
        top = max(max(tot), 1)
        hour = datetime.now().hour
        c.line([(x0, (gy0 + gy1) / 2), (cx1, (gy0 + gy1) / 2)], GRID, 1)
        for h in range(24):
            bx = x0 + h * (w + gap)
            if h > hour or not tot[h]:
                c.rect((bx, gy1 - 3, bx + w, gy1), 1.5, fill=GRID if h > hour else TRACK)
                continue
            bh = max((gy1 - gy0) * tot[h] / top, 3)
            oh = bh * u.hourly_out[h] / tot[h]
            dim = 0 if h == hour else 0.35
            c.rect((bx, gy1 - bh, bx + w, gy1), 2, fill=mix(cin, CARD, dim))
            if oh >= 1:
                c.rect((bx, gy1 - oh, bx + w, gy1), 2, fill=mix(cout, CARD, dim))
        ft = ui(19, "Regular")
        for h in (0, 6, 12, 18):
            c.text((x0 + h * (w + gap), y1 - 8), f"{h:02d}", ft, DIM, "lm")
        c.text((cx1, y1 - 8), "24", ft, DIM, "rm")
