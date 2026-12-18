"""Zero-dependency deterministic PNG generator for CampusBench v0.4 vision tasks.

No明文 answer spoilers: V1 removes explicit outlier coordinate text, V2 removes red
overflow hint line and embeds a Table-vs-Figure value contradiction, V3 removes
numbers above bars and adds a 4th model with fine gridlines for true visual reading.
"""
import struct
import zlib

FONT = {
    " ": [0, 0, 0, 0, 0, 0, 0],
    "0": [14, 17, 19, 21, 25, 17, 14],
    "1": [4, 12, 4, 4, 4, 4, 14],
    "2": [14, 17, 1, 2, 4, 8, 31],
    "3": [31, 2, 4, 2, 1, 17, 14],
    "4": [2, 6, 10, 18, 31, 2, 2],
    "5": [31, 16, 30, 1, 1, 17, 14],
    "6": [6, 8, 16, 30, 17, 17, 14],
    "7": [31, 1, 2, 4, 8, 8, 8],
    "8": [14, 17, 17, 14, 17, 17, 14],
    "9": [14, 17, 17, 15, 1, 2, 12],
    "A": [14, 17, 17, 31, 17, 17, 17],
    "B": [30, 17, 17, 30, 17, 17, 30],
    "C": [14, 17, 16, 16, 16, 17, 14],
    "D": [28, 18, 17, 17, 17, 18, 28],
    "E": [31, 16, 16, 30, 16, 16, 31],
    "F": [31, 16, 16, 30, 16, 16, 16],
    "G": [14, 17, 16, 23, 17, 17, 15],
    "H": [17, 17, 17, 31, 17, 17, 17],
    "I": [14, 4, 4, 4, 4, 4, 14],
    "J": [7, 2, 2, 2, 2, 18, 12],
    "K": [17, 18, 20, 24, 20, 18, 17],
    "L": [16, 16, 16, 16, 16, 16, 31],
    "M": [17, 27, 21, 21, 17, 17, 17],
    "N": [17, 17, 25, 21, 19, 17, 17],
    "O": [14, 17, 17, 17, 17, 17, 14],
    "P": [30, 17, 17, 30, 16, 16, 16],
    "Q": [14, 17, 17, 17, 21, 18, 13],
    "R": [30, 17, 17, 30, 20, 18, 17],
    "S": [15, 16, 16, 14, 1, 1, 30],
    "T": [31, 4, 4, 4, 4, 4, 4],
    "U": [17, 17, 17, 17, 17, 17, 14],
    "V": [17, 17, 17, 17, 17, 10, 4],
    "W": [17, 17, 17, 21, 21, 21, 10],
    "X": [17, 17, 10, 4, 10, 17, 17],
    "Y": [17, 17, 10, 4, 4, 4, 4],
    "Z": [31, 1, 2, 4, 8, 16, 31],
    ".": [0, 0, 0, 0, 0, 12, 12],
    ",": [0, 0, 0, 0, 4, 4, 8],
    ":": [0, 12, 12, 0, 12, 12, 0],
    "-": [0, 0, 0, 31, 0, 0, 0],
    "+": [0, 4, 4, 31, 4, 4, 0],
    "=": [0, 0, 31, 0, 31, 0, 0],
    "(": [2, 4, 8, 8, 8, 4, 2],
    ")": [8, 4, 2, 2, 2, 4, 8],
    "%": [25, 25, 2, 4, 8, 19, 19],
    "/": [1, 2, 2, 4, 8, 8, 16],
    "|": [4, 4, 4, 4, 4, 4, 4],
}


class Canvas:
    def __init__(self, width, height, bg=(255, 255, 255)):
        self.w = width
        self.h = height
        self.buf = bytearray(bytes(bg) * (width * height))

    def px(self, x, y, color):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.buf[i:i + 3] = bytes(color)

    def rect(self, x, y, w, h, color, fill=True):
        if fill:
            x0, x1 = max(0, x), min(self.w, x + w)
            y0, y1 = max(0, y), min(self.h, y + h)
            row = bytes(color) * max(0, x1 - x0)
            for yy in range(y0, y1):
                i = (yy * self.w + x0) * 3
                self.buf[i:i + len(row)] = row
        else:
            self.rect(x, y, w, 2, color, True)
            self.rect(x, y + h - 2, w, 2, color, True)
            self.rect(x, y, 2, h, color, True)
            self.rect(x + w - 2, y, 2, h, color, True)

    def hline(self, x0, x1, y, color, dash=0, thick=1):
        for x in range(x0, x1 + 1):
            if dash and ((x - x0) // dash) % 2 == 1:
                continue
            for dy in range(thick):
                self.px(x, y + dy, color)

    def vline(self, x, y0, y1, color, dash=0, thick=1):
        for y in range(y0, y1 + 1):
            if dash and ((y - y0) // dash) % 2 == 1:
                continue
            for dx in range(thick):
                self.px(x + dx, y, color)

    def circle(self, cx, cy, r, color):
        r2 = r * r
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if dx * dx + dy * dy <= r2:
                    self.px(cx + dx, cy + dy, color)

    def text(self, x, y, s, color=(20, 20, 20), scale=2):
        cx = x
        for ch in s.upper():
            glyph = FONT.get(ch, FONT[" "])
            for ry, bits in enumerate(glyph):
                for rx in range(5):
                    if bits & (1 << (4 - rx)):
                        self.rect(cx + rx * scale, y + ry * scale, scale, scale, color)
            cx += 6 * scale

    def to_png(self):
        raw = bytearray()
        stride = self.w * 3
        for y in range(self.h):
            raw.append(0)
            raw.extend(self.buf[y * stride:(y + 1) * stride])

        def chunk(tag, data):
            body = tag + data
            return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

        ihdr = struct.pack(">IIBBBBB", self.w, self.h, 8, 2, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b"")


def make_residual_png():
    """V1 Hard: NO coordinate text label on the red outlier! Model must read grid axes."""
    c = Canvas(660, 420, (252, 253, 255))
    c.text(120, 16, "RESIDUALS VS FITTED (X)", (20, 35, 60), scale=3)
    left, right, top, bottom = 95, 615, 65, 355
    # X range: [0, 52], Y range: [-30, +50] -> total Y span = 80
    def to_xy(xv, rv):
        px = left + int(xv / 52.0 * (right - left))
        py = bottom - int((rv + 30.0) / 80.0 * (bottom - top))
        return px, py

    c.rect(left, top, right - left, bottom - top, (120, 130, 145), fill=False)
    # Fine gridlines
    for xv in range(0, 55, 5):
        px, _ = to_xy(xv, 0)
        c.vline(px, top, bottom, (232, 236, 242), dash=0, thick=1)
        if xv % 10 == 0:
            c.vline(px, bottom, bottom + 6, (30, 30, 30), thick=2)
            c.text(px - (10 if xv >= 10 else 4), bottom + 12, str(xv), (30, 30, 30), scale=2)
    for rv in range(-30, 51, 10):
        _, py = to_xy(0, rv)
        if rv == 0:
            c.hline(left, right, py, (110, 115, 125), dash=6, thick=2)
        else:
            c.hline(left, right, py, (232, 236, 242), dash=0, thick=1)
        c.hline(left - 6, left, py, (30, 30, 30), thick=2)
        lbl = str(rv)
        c.text(left - 14 - len(lbl) * 12, py - 6, lbl, (30, 30, 30), scale=2)

    c.text(300, 388, "FITTED X", (35, 35, 35), scale=2)
    c.text(12, 65, "RES", (35, 35, 35), scale=2)

    # Funnel-shaped heteroscedasticity points
    points = [
        (6, 1), (8, -2), (10, 2), (12, -2), (14, 3), (16, -4),
        (18, 5), (20, -6), (22, 6), (24, -8), (26, 9), (28, -10),
        (30, 11), (32, -13), (34, 14), (36, -15), (38, 17), (40, -18),
        (42, 20), (44, -21), (46, 22), (48, -24), (50, 25),
    ]
    for xv, rv in points:
        px, py = to_xy(xv, rv)
        c.circle(px, py, 5, (35, 100, 210))

    # Isolated red outlier at (40, +40) — NO coordinate text!
    ox, oy = to_xy(40, 40)
    c.circle(ox, oy, 7, (220, 35, 35))
    return c.to_png()


def make_page_qa_png():
    """V2 Hard: No red hint line! 3 real defects:
    1) Table overflows right page margin (white page ends at x=540 on grey backdrop)
    2) Text cites Fig. 1, caption says Fig. 3
    3) Table says OURS=88.5% > BASELINE=81.2%, but bar chart draws OURS much shorter than BASELINE!
    """
    c = Canvas(660, 460, (205, 210, 218))
    # White page sheet (x=40..540)
    c.rect(40, 18, 500, 424, (255, 255, 255), fill=True)
    c.rect(40, 18, 500, 424, (130, 138, 150), fill=False)
    c.text(64, 34, "SECTION 2. EXPERIMENTAL RESULTS", (20, 25, 40), scale=2)
    c.text(64, 66, "TABLE 1 LISTS SCORES. SEE FIG. 1.", (40, 45, 55), scale=2)
    # Table overflowing past page right border (x=540 -> x=624)
    tx, ty = 64, 104
    c.rect(tx, ty, 560, 90, (246, 248, 252), fill=True)
    c.rect(tx, ty, 560, 90, (40, 55, 85), fill=False)
    c.hline(tx, tx + 560, ty + 30, (40, 55, 85), thick=2)
    c.hline(tx, tx + 560, ty + 60, (180, 190, 205), thick=1)
    for vx in (tx + 170, tx + 340):
        c.vline(vx, ty, ty + 90, (150, 160, 175), thick=1)
    c.text(tx + 12, ty + 8, "MODEL", (20, 30, 50), scale=2)
    c.text(tx + 185, ty + 8, "ACCURACY", (20, 30, 50), scale=2)
    c.text(tx + 355, ty + 8, "LATENCY / MEM", (20, 30, 50), scale=2)
    c.text(tx + 12, ty + 38, "BASELINE", (30, 30, 30), scale=2)
    c.text(tx + 185, ty + 38, "81.2%", (30, 30, 30), scale=2)
    c.text(tx + 355, ty + 38, "125 MS / 1.8 GB", (30, 30, 30), scale=2)
    c.text(tx + 12, ty + 68, "OURS", (30, 30, 30), scale=2)
    c.text(tx + 185, ty + 68, "88.5%", (30, 30, 30), scale=2)
    c.text(tx + 355, ty + 68, "140 MS / 1.9 GB", (30, 30, 30), scale=2)

    # Figure box: contradicting Table 1 (BASELINE bar is tall ~81, OURS bar is tiny ~42!)
    fx, fy, fw, fh = 96, 224, 385, 160
    c.rect(fx, fy, fw, fh, (242, 246, 251), fill=True)
    c.rect(fx, fy, fw, fh, (90, 105, 130), fill=False)
    for pct, gy in [(100, fy + 20), (50, fy + 75), (0, fy + 130)]:
        c.hline(fx + 54, fx + fw - 14, gy, (215, 222, 232), thick=1)
        c.text(fx + 6, gy - 6, str(pct), (50, 55, 65), scale=2)
    # BASELINE = 81% -> height ~89px
    c.rect(fx + 100, fy + 130 - 89, 70, 89, (60, 130, 210), fill=True)
    c.text(fx + 86, fy + 138, "BASELINE", (30, 35, 45), scale=2)
    # OURS = 42% (contradicts 88.5% in Table 1!) -> height ~46px
    c.rect(fx + 245, fy + 130 - 46, 70, 46, (60, 170, 120), fill=True)
    c.text(fx + 255, fy + 138, "OURS", (30, 35, 45), scale=2)
    c.text(115, 398, "FIG. 3: ACCURACY (%)", (30, 35, 45), scale=2)
    return c.to_png()


def make_chart_eval_png():
    """V3 Hard: 4 models (BASE, M-A, M-B, M-C), NO bar-top numeric labels!
    Model must read values from horizontal gridlines and apply dual constraint:
    Accuracy >= 82% AND Latency <= 180ms -> M-A (Acc=85, Lat=150) vs M-C (Acc=80, Lat=120) vs M-B (Acc=90, Lat=360).
    """
    c = Canvas(760, 420, (252, 253, 255))
    c.text(135, 16, "MODEL ACCURACY VS LATENCY", (20, 35, 60), scale=3)

    # Left panel: Accuracy (%) scale 50..100 (height 240px -> 4.8 px per %)
    lx, ly, lw, lh = 72, 92, 290, 240
    c.text(130, 62, "ACCURACY (%)", (30, 70, 140), scale=2)
    c.rect(lx, ly, lw, lh, (140, 150, 165), fill=False)
    for v in range(50, 101, 10):
        gy = ly + lh - int((v - 50) * 4.8)
        c.hline(lx, lx + lw, gy, (226, 231, 238), thick=1)
        c.hline(lx - 5, lx, gy, (40, 40, 40), thick=2)
        c.text(lx - 10 - len(str(v)) * 12, gy - 6, str(v), (40, 40, 40), scale=2)
    # Dashed threshold at 82%
    acc_lim_y = ly + lh - int((82 - 50) * 4.8)
    c.hline(lx, lx + lw, acc_lim_y, (30, 130, 70), dash=5, thick=2)
    acc_vals = [("BASE", 75, (110, 140, 190)), ("M-A", 85, (40, 150, 95)), ("M-B", 90, (215, 130, 40)), ("M-C", 80, (120, 105, 185))]
    for idx, (lbl, val, col) in enumerate(acc_vals):
        bx = lx + 18 + idx * 68
        bh = int((val - 50) * 4.8)
        c.rect(bx, ly + lh - bh, 42, bh, col, fill=True)
        c.text(bx - 2, ly + lh + 12, lbl, (30, 30, 30), scale=2)

    # Right panel: Latency (ms) scale 0..400 (height 240px -> 0.6 px per ms)
    rx, ry, rw, rh = 445, 92, 290, 240
    c.text(500, 62, "LATENCY (MS)", (160, 45, 45), scale=2)
    c.rect(rx, ry, rw, rh, (140, 150, 165), fill=False)
    for v in range(0, 401, 50):
        gy = ry + rh - int(v * 0.6)
        c.hline(rx, rx + rw, gy, (226, 231, 238), thick=1)
        c.hline(rx - 5, rx, gy, (40, 40, 40), thick=2)
        if v % 100 == 0:
            c.text(rx - 10 - len(str(v)) * 12, gy - 6, str(v), (40, 40, 40), scale=2)
    lat_lim_y = ry + rh - int(180 * 0.6)
    c.hline(rx, rx + rw, lat_lim_y, (210, 35, 35), dash=5, thick=2)
    c.text(rx + 6, lat_lim_y - 18, "MAX 180", (200, 30, 30), scale=2)
    lat_vals = [("BASE", 100, (110, 140, 190)), ("M-A", 150, (40, 150, 95)), ("M-B", 350, (215, 60, 50)), ("M-C", 120, (120, 105, 185))]
    for idx, (lbl, val, col) in enumerate(lat_vals):
        bx = rx + 18 + idx * 68
        bh = int(val * 0.6)
        c.rect(bx, ry + rh - bh, 42, bh, col, fill=True)
        c.text(bx - 2, ry + rh + 12, lbl, (30, 30, 30), scale=2)
    return c.to_png()


VISION_IMAGES = {
    "V1_residual.png": make_residual_png,
    "V2_page_qa.png": make_page_qa_png,
    "V3_chart.png": make_chart_eval_png,
}


def generate_all(folder):
    folder.mkdir(parents=True, exist_ok=True)
    written = {}
    for name, builder in VISION_IMAGES.items():
        raw = builder()
        (folder / name).write_bytes(raw)
        written[name] = len(raw)
    return written
