"""The original layout: clock panel, 3x2 metric tiles with sparklines, Claude / Codex usage cards."""

import time
from datetime import datetime, timezone

from PIL import Image, ImageDraw

from lcd import HEIGHT, WIDTH

from .base import SPAN, Renderer, font, fmt_rate, fmt_span, fmt_tokens, mix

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

CLOCK_X1 = 276
AI_X0 = 1270


def level_color(pct: float, base):
    if pct >= 90:
        return RED
    if pct >= 75:
        return AMBER
    return base


def short_rate(bps: float) -> str:
    v, unit = fmt_rate(bps)
    return v + ("B" if unit == "B/s" else unit[0])


def remaining(win) -> str:
    if win.reset is None:
        return "-"
    sec = (win.reset - datetime.now(timezone.utc)).total_seconds()
    return "reset" if sec <= 0 else fmt_span(sec)


class Classic(Renderer):
    M = 16
    TILE_H = (HEIGHT - 16 * 3) // 2

    def render(self) -> Image.Image:
        img = Image.new("RGB", (WIDTH, HEIGHT), BG)
        d = ImageDraw.Draw(img)
        M, TH = self.M, self.TILE_H
        f_num_l = font("bahnschrift.ttf", 64, "SemiBold")

        self.clock(d, (M, M, CLOCK_X1, HEIGHT - M))

        s, g = self.s, self.s.gpu_info
        x0, tw = CLOCK_X1 + M, (AI_X0 - CLOCK_X1 - 4 * M) // 3
        cols = [x0 + i * (tw + M) for i in range(3)]
        rows = [M, M * 2 + TH]
        box = lambda col, row: (cols[col], rows[row], cols[col] + tw, rows[row] + TH)  # noqa: E731

        cpu = s.cpu[-1] if s.cpu else 0
        self.tile(d, box(0, 0), "CPU", C_CPU, f"{cpu:.0f}", "%",
                  [f"{s.physical}C / {len(s.cores)}T", f"peak {max(s.cores, default=0):.0f}%"], s.cpu, 100, cpu, f_num_l)
        if g:
            gpu_sub = [f"{g['temp']}°C · {g['power']:.0f}W"]
            if "fan" in g:
                gpu_sub.append(f"fan {g['fan']}%")
            self.tile(d, box(1, 0), "GPU", C_GPU, f"{g['util']}", "%", gpu_sub, s.gpu, 100, g["util"], f_num_l)
        else:
            self.tile(d, box(1, 0), "GPU", C_GPU, "-", "", ["NVML unavailable"], s.gpu, 100, 0, f_num_l)
        self.tile(d, box(2, 0), "MEMORY", C_RAM, f"{s.ram_pct:.0f}", "%",
                  [f"{s.ram_used:.1f} / {s.ram_total:.0f} GB"], s.ram, 100, s.ram_pct, f_num_l)
        down, up = (s.net_down[-1] if s.net_down else 0), (s.net_up[-1] if s.net_up else 0)
        self.tile(d, box(0, 1), "NETWORK", C_NET, short_rate(down), "/s", [f"up {short_rate(up)}/s"],
                  s.net_down, None, 0, f_num_l)
        rd, wr = (s.disk_read[-1] if s.disk_read else 0), (s.disk_write[-1] if s.disk_write else 0)
        disk_c = next((pct for name, pct, _ in s.drives if name == "C"), 0)
        self.tile(d, box(1, 1), "DISK", C_DISK, short_rate(rd + wr), "/s",
                  [f"R {short_rate(rd)}  W {short_rate(wr)}", f"C: {disk_c:.0f}%"],
                  [a + b for a, b in zip(s.disk_read, s.disk_write)], None, 0, f_num_l)
        if g:
            vp = g["mem_used"] / g["mem_total"] * 100
            self.tile(d, box(2, 1), "VRAM", C_VRAM, f"{vp:.0f}", "%",
                      [f"{g['mem_used']:.1f} / {g['mem_total']:.0f} GB"], s.vram, 100, vp, f_num_l)

        self.ai_card(d, (AI_X0, rows[0], WIDTH - M, rows[0] + TH), "Claude", C_CLAUDE, self.claude)
        self.ai_card(d, (AI_X0, rows[1], WIDTH - M, rows[1] + TH), "Codex", C_CODEX, self.codex)
        return img

    def card(self, d: ImageDraw.ImageDraw, box) -> None:
        d.rounded_rectangle(box, radius=20, fill=CARD)

    def clock(self, d: ImageDraw.ImageDraw, box) -> None:
        self.card(d, box)
        x0, y0, x1, y1 = box
        cx = (x0 + x1) // 2
        now = datetime.now()
        d.text((cx, y0 + 40), now.strftime("%a, %b %d").upper(), font=font("seguisb.ttf", 22), fill=MUTED, anchor="mt")
        d.text((cx, y0 + 175), now.strftime("%H:%M"), font=font("bahnschrift.ttf", 96), fill=TEXT, anchor="mm")
        d.text((cx, y0 + 265), now.strftime("%S"), font=font("bahnschrift.ttf", 34, "SemiBold"), fill=DIM, anchor="mm")
        d.line((x0 + 30, y1 - 100, x1 - 30, y1 - 100), fill=TRACK, width=2)
        d.text((cx, y1 - 70), self.host, font=font("seguisb.ttf", 22), fill=TEXT, anchor="mm")
        d.text((cx, y1 - 38), f"uptime {fmt_span(time.time() - self.s.boot)}", font=font("segoeui.ttf", 19),
               fill=MUTED, anchor="mm")

    def tile(self, d, box, label, color, value, unit, subs, hist, hmax, pct, f_num_l) -> None:
        self.card(d, box)
        x0, y0, x1, y1 = box
        p, f_small = 20, font("segoeui.ttf", 19)
        d.ellipse((x0 + p, y0 + p + 6, x0 + p + 10, y0 + p + 16), fill=color)
        d.text((x0 + p + 18, y0 + p), label, font=font("seguisb.ttf", 22), fill=MUTED)
        vcol = level_color(pct, TEXT) if hmax else TEXT
        d.text((x0 + p, y0 + 50), value, font=f_num_l, fill=vcol)
        vw = d.textlength(value, font=f_num_l)
        d.text((x0 + p + vw + 6, y0 + 84), unit, font=font("bahnschrift.ttf", 26, "Regular"), fill=MUTED)
        if subs:
            d.text((x0 + p, y0 + 128), subs[0], font=f_small, fill=TEXT, anchor="lm")
        if len(subs) > 1:
            d.text((x1 - p, y0 + 128), subs[1], font=f_small, fill=MUTED, anchor="rm")
        self.spark(d, (x0 + p, y0 + 150, x1 - p, y1 - 14), hist, hmax, color)

    def spark(self, d, box, hist, hmax, color) -> None:
        x0, y0, x1, y1 = box
        vals = list(hist)[-SPAN:]
        if len(vals) < 2:
            return
        top = hmax or max(max(vals), 1.0) * 1.15
        step = (x1 - x0) / (SPAN - 1)
        sx = x1 - (len(vals) - 1) * step
        pts = [(sx + i * step, y1 - min(v / top, 1.0) * (y1 - y0)) for i, v in enumerate(vals)]
        d.polygon([(sx, y1)] + pts + [(x1, y1)], fill=mix(CARD, color, 0.18))
        d.line(pts, fill=color, width=3, joint="curve")

    def ai_card(self, d, box, name, color, u) -> None:
        self.card(d, box)
        x0, y0, x1, y1 = box
        p, f_small, f_title = 24, font("segoeui.ttf", 19), font("segoeuib.ttf", 34)
        d.rounded_rectangle((x0, y0 + 20, x0 + 6, y1 - 20), radius=3, fill=color)
        d.text((x0 + p + 4, y0 + 14), name, font=f_title, fill=TEXT)
        nw = d.textlength(name, font=f_title)
        if u.plan:
            tx = x0 + p + 4 + nw + 14
            pw = d.textlength(u.plan, font=f_small) + 20
            d.rounded_rectangle((tx, y0 + 24, tx + pw, y0 + 52), radius=14, fill=mix(CARD, color, 0.25))
            d.text((tx + pw / 2, y0 + 38), u.plan, font=f_small, fill=color, anchor="mm")
        right = f"today  in {fmt_tokens(u.tok_in)}  ·  out {fmt_tokens(u.tok_out)}"
        d.text((x1 - p, y0 + 38), right, font=f_small, fill=MUTED, anchor="rm")
        if u.error:
            d.text((x1 - p, y0 + 64), u.error, font=f_small, fill=AMBER, anchor="rm")

        for i, (label, win) in enumerate((("5H", u.five), ("WEEK", u.week))):
            self.usage_row(d, x0 + p + 4, x1 - p, y0 + 92 + i * 58, label, win, color)

    def usage_row(self, d, x0, x1, y, label, win, color) -> None:
        pct = win.state()[0]
        f_num_m = font("bahnschrift.ttf", 34, "SemiBold")
        d.text((x0, y + 14), label, font=font("seguisb.ttf", 22), fill=MUTED, anchor="lm")
        bx0, bx1 = x0 + 78, x1 - 220
        d.rounded_rectangle((bx0, y, bx1, y + 28), radius=14, fill=TRACK)
        if pct is not None:
            w = (bx1 - bx0) * min(max(pct, 0), 100) / 100
            if w > 0:
                d.rounded_rectangle((bx0, y, bx0 + max(w, 28), y + 28), radius=14, fill=level_color(pct, color))
            d.text((bx1 + 20, y + 14), f"{pct:.0f}%", font=f_num_m, fill=level_color(pct, TEXT), anchor="lm")
        else:
            d.text((bx1 + 20, y + 14), "--", font=f_num_m, fill=DIM, anchor="lm")
        d.text((x1, y + 14), remaining(win), font=font("bahnschrift.ttf", 26, "Regular"), fill=MUTED, anchor="rm")
