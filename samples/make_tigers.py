"""Renders a 5 s, 9:16 cartoon clip of two tigers dancing (beat = 120 bpm, both jump at 3.4-4.2 s).

Usage: python make_tigers.py [out.mp4] [frame_dir]     needs Pillow and ffmpeg
Used as a safe test clip for the editor: it has a clear "peak" moment (the jump) to line music up with.
"""
import math, os, random, subprocess, sys, tempfile
from PIL import Image, ImageDraw

W, H, S, FPS, N = 540, 960, 2, 24, 120
OUT = sys.argv[1] if len(sys.argv) > 1 else "tigers_dancing.mp4"
TMP = sys.argv[2] if len(sys.argv) > 2 else tempfile.mkdtemp(prefix="tigers_")
os.makedirs(TMP, exist_ok=True)
BLACK, CREAM, PINK = (30, 22, 20), (255, 236, 200), (230, 120, 130)

# background: purple-to-navy gradient, wooden stage floor
bg = Image.new("RGB", (W * S, H * S))
bd = ImageDraw.Draw(bg)
for y in range(H * S):
    u = y / (H * S)
    bd.line([0, y, W * S, y], fill=(int(70 - 40 * u), int(30 + 10 * u), int(110 - 20 * u)))
FLOOR = 800
bd.rectangle([0, FLOOR * S, W * S, H * S], fill=(92, 58, 70))
for k in range(-6, 14):
    bd.line([(W / 2 + k * 40) * S, FLOOR * S, (W / 2 + k * 120 - 3 * W / 2 + W / 2) * S, H * S], fill=(70, 42, 54), width=3 * S)
bd.line([0, FLOOR * S, W * S, FLOOR * S], fill=(140, 96, 100), width=4 * S)


def lift_at(t):
    if 3.4 <= t < 4.2:
        u = (t - 3.4) / 0.8
        return 250 * 4 * u * (1 - u), True
    return abs(math.sin(math.pi * t / 0.5)) * 16, False


def tiger(d, cx, cy, t, ph, s, body, style):
    lift, air = lift_at(t)
    w = 2 * math.pi / 1.0

    def P(dx, dy):
        return ((cx + dx * s) * S, (cy - lift - dy * s) * S)

    def R(v):
        return v * s * S

    def ell(dx, dy, rx, ry, fill):
        x, y = P(dx, dy)
        d.ellipse([x - R(rx), y - R(ry), x + R(rx), y + R(ry)], fill=fill)

    def seg(a, b, wd, fill):
        d.line([*a, *b], fill=fill, width=int(R(wd)))
        for x, y in (a, b):
            d.ellipse([x - R(wd) / 2, y - R(wd) / 2, x + R(wd) / 2, y + R(wd) / 2], fill=fill)

    # tail (striped, wavy)
    pts = [P(-55 - 85 * u, 70 + 75 * math.sin(u * 2.4 + w * t + ph) + 40 * u) for u in [k / 8 for k in range(9)]]
    for k in range(8):
        seg(pts[k], pts[k + 1], 22, BLACK if k % 2 else body)
    # legs
    for side in (-1, 1):
        sp = w * t + (0 if side < 0 else math.pi) + ph
        fx = side * (55 if air else 36 + math.sin(sp) * 22)
        fy = 45 if air else max(0, math.sin(sp + math.pi / 2)) * 16
        seg(P(side * 30, 105), P(fx, fy + 14), 44, body)
        ell(fx, fy + 10, 36, 16, CREAM)
    # torso, belly, stripes
    ell(0, 190, 72, 105, body)
    ell(0, 185, 44, 72, CREAM)
    for k in range(4):
        y = 140 + k * 36
        edge = 72 * math.sqrt(max(0, 1 - ((y - 190) / 105) ** 2))
        for side in (-1, 1):
            seg(P(side * edge, y), P(side * (edge - 30), y - 6), 9, BLACK)
    # arms
    for side in (-1, 1):
        sh = (side * 58, 265)
        a = side * 0.45 if air else side * (1.05 + 0.85 * math.sin(w * t + ph + (0 if side < 0 else math.pi)))
        hand = (sh[0] + 100 * math.sin(a), sh[1] + 100 * math.cos(a))
        seg(P(*sh), P(*hand), 36, body)
        ell(hand[0], hand[1], 22, 22, CREAM)
    # head
    hx = 7 * math.sin(w * t * 0.5 + ph)
    for side in (-1, 1):
        ell(hx + side * 48, 405, 24, 24, body)
        ell(hx + side * 48, 404, 12, 12, PINK)
    ell(hx, 350, 70, 62, body)
    for dx, dy, ex, ey in [(0, 408, 0, 386), (-20, 404, -14, 388), (20, 404, 14, 388),
                           (-70, 350, -50, 345), (-68, 333, -50, 334), (70, 350, 50, 345), (68, 333, 50, 334)]:
        seg(P(hx + dx, dy), P(hx + ex, ey), 8, BLACK)
    ell(hx, 332, 38, 27, CREAM)
    nx, ny = P(hx, 342)
    d.polygon([(nx - R(11), ny - R(7)), (nx + R(11), ny - R(7)), (nx, ny + R(7))], fill=(60, 30, 40))
    mx, my = P(hx, 322)
    if air:
        ell(hx, 316, 17, 13, (110, 20, 40))
        ell(hx, 310, 10, 6, PINK)
    else:
        d.arc([mx - R(17), my - R(12), mx + R(17), my + R(10)], 15, 165, fill=BLACK, width=int(R(4)))
    for side in (-1, 1):
        for ey in (340, 326):
            seg(P(hx + side * 30, 332), P(hx + side * 80, ey), 2.5, (255, 255, 255))
    if style == "shades":
        for side in (-1, 1):
            ell(hx + side * 27, 362, 21, 16, BLACK)
        seg(P(hx - 8, 363), P(hx + 8, 363), 4, BLACK)
    else:
        for side in (-1, 1):
            ell(hx + side * 26, 362, 13, 15, (255, 255, 255))
            ell(hx + side * 26 + 2, 360, 6, 8, BLACK)
        bx, by = P(0, 282)
        d.polygon([(bx, by), (bx - R(32), by + R(15)), (bx - R(32), by - R(15))], fill=(210, 40, 50))
        d.polygon([(bx, by), (bx + R(32), by + R(15)), (bx + R(32), by - R(15))], fill=(210, 40, 50))
        d.ellipse([bx - R(8), by - R(8), bx + R(8), by + R(8)], fill=(150, 20, 30))


rng = random.Random(3)
confetti = [(rng.uniform(0, W), rng.uniform(-300, 0), rng.uniform(260, 420), rng.choice([(255, 90, 90), (255, 210, 60), (90, 220, 150), (110, 170, 255), (255, 140, 220)])) for _ in range(70)]

for i in range(N):
    t = i / FPS
    img = bg.convert("RGBA")
    ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    for k, x0 in enumerate((110, 430)):  # swaying spotlights
        sway = 90 * math.sin(2 * math.pi * t / 2.0 + k * math.pi)
        od.polygon([(x0 * S, 0), ((x0 + sway - 130) * S, FLOOR * S), ((x0 + sway + 130) * S, FLOOR * S)], fill=(255, 245, 200, 38))
    for cx in (150, 390):  # shadows
        lift, _ = lift_at(t)
        r = 80 * (1 - min(lift, 250) / 400)
        od.ellipse([(cx - r) * S, (FLOOR - 10) * S, (cx + r) * S, (FLOOR + 14) * S], fill=(0, 0, 0, 90))
    img = Image.alpha_composite(img, ov)
    d = ImageDraw.Draw(img)
    tiger(d, 150, FLOOR, t, 0.0, 0.85, (240, 130, 30), "bow")
    tiger(d, 390, FLOOR, t, 0.5, 0.85, (250, 160, 50), "shades")
    if t >= 3.9:  # confetti after the jump lands
        for x, y0, v, col in confetti:
            y = y0 + (t - 3.9) * v + 160
            if 0 <= y < H:
                d.rectangle([x * S, y * S, (x + 8) * S, (y + 14) * S], fill=col)
    img.convert("RGB").resize((W, H), Image.LANCZOS).save(f"{TMP}/{i:03d}.png")

subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-framerate", str(FPS), "-i", f"{TMP}/%03d.png",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", OUT], check=True)
print("wrote", OUT)
