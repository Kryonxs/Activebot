"""Анимированная карточка репутации: фиолетовый фон с переливающимся блеском,
3D-логотип, объёмные знаки привилегий и полоска, цвет которой совпадает
с цветом цифр репутации."""
import io
import math
import os

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from db import MAX_REP

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 900, 480
FRAMES, DURATION = 24, 70          # кадров и миллисекунд на кадр
BAR = (50, 372, 850, 396)          # полоска: лево, верх, право, низ
S = 4                              # сглаживание смайлика

# (от какой репутации, настроение, подпись, цвет подписи) — пороги можно менять
MOODS = [
    (12000, "delight", "", (110,235,150)),
    (10000, "happy", "", (110,235,150)),
    (7000, "calm", "", (245,215,100)),
    (5000, "doubt", "", (245,180,100)),
    (3000, "sad", "", (245,180,100)),
    (1000, "cry", "", (255,95,95)),
    (351, "rage", "", (255,95,95)),
    (0, "skull", "", (160,20,25)),
]

def scaled_rep(rep, maximum=MAX_REP):
    """Keep the absolute 0–350 skull range, scale the rest with the maximum."""
    if maximum == 15000 or rep <= 350:
        return rep
    return 351 + (rep - 351) * 14649 / max(1, maximum - 351)


def reputation_colors(rep, maximum=MAX_REP):
    """(text, bar-light, bar-dark) for the reputation number and scale."""
    value = scaled_rep(rep, maximum)
    if value >= 10000:
        return (118, 238, 156), (96, 232, 138), (22, 154, 82)
    if value >= 7000:
        return (250, 224, 104), (253, 224, 71), (190, 132, 8)
    if value >= 3000:
        return (255, 178, 98), (251, 146, 60), (194, 65, 12)
    if value >= 351:
        return (255, 118, 118), (248, 113, 113), (185, 28, 28)
    return (255, 96, 96), (196, 42, 46), (110, 16, 24)


def mood_for(rep, maximum=MAX_REP):
    scaled = scaled_rep(rep, maximum)
    return next(m for m in MOODS if scaled >= m[0])


def font(size, style="Bold"):
    f = ImageFont.truetype(os.path.join(HERE, "fonts", "Montserrat.ttf"), size)
    f.set_variation_by_name(style)
    return f


def gradient(size, top, bottom):
    mask = Image.linear_gradient("L").resize(size)
    return Image.composite(Image.new("RGB", size, bottom), Image.new("RGB", size, top), mask)


def hgradient(size, left, right):
    """Horizontal gradient used by the reputation bar."""
    width, height = size
    strip = Image.new("RGB", (max(1, width), 1))
    pixels = strip.load()
    for x in range(max(1, width)):
        t = x / max(1, width - 1)
        pixels[x, 0] = tuple(round(left[c] + (right[c] - left[c]) * t) for c in range(3))
    return strip.resize((max(1, width), max(1, height)), Image.Resampling.BILINEAR)


def glow(img, xy, radius, color, alpha):
    layer = Image.new("L", img.size, 0)
    x, y = xy
    ImageDraw.Draw(layer).ellipse((x - radius, y - radius, x + radius, y + radius), fill=alpha)
    img.paste(color, (0, 0), layer.filter(ImageFilter.GaussianBlur(radius * 0.6)))


# ---------- 3D-значок ----------
def server_tile():
    """Прозрачный логотип без квадратной плитки. Свой логотип — assets/logo.png."""
    size = 300
    tile = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    path = os.path.join(HERE, "assets", "logo.png")
    if os.path.exists(path):
        logo = Image.open(path).convert("RGBA")
        logo.thumbnail((250, 250), Image.LANCZOS)
        pos = ((size - logo.width) // 2, (size - logo.height) // 2)
        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        layer.alpha_composite(logo, pos)
        # мягкое фиолетовое свечение вместо рамки
        blur = layer.filter(ImageFilter.GaussianBlur(16))
        tint = Image.new("RGBA", (size, size), (168, 92, 255, 0))
        tint.putalpha(blur.getchannel("A"))
        tile.alpha_composite(tint)
        tile.alpha_composite(layer)
    else:
        ImageDraw.Draw(tile).text((size // 2, size // 2), "N", font=font(230, "ExtraBold"),
                                  fill=(205, 118, 255, 255), anchor="mm")
    return tile


def side_of(face, color):
    side = Image.new("RGBA", face.size, color + (0,))
    side.putalpha(face.getchannel("A"))
    return side


def draw_3d(frame, tile, phase):
    """Вращает логотип на 360°, оставляя его строго на одном месте."""
    angle = phase * 2 * math.pi
    cosine = math.cos(angle)
    width = max(2, int(150 * abs(cosine)))
    face = tile.resize((width, 150), Image.LANCZOS)
    if cosine < 0:
        face = face.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    side = side_of(face, (102, 44, 172))
    x = 760 - width // 2
    y = 24
    depth = int(18 * math.sin(angle))
    step = 1 if depth >= 0 else -1
    for d in range(abs(depth), 0, -1):
        frame.alpha_composite(side, (x + step * d, y + abs(d) // 5))
    frame.alpha_composite(face, (x, y))


# ---------- Смайлик ----------
def emoji(mood, phase):
    if mood in ('skull','frozen'):
        return emblem(mood, phase)
    if mood == 'delight': mood = 'happy'
    size = 120 * S
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    wave = math.sin(phase * 2 * math.pi)

    def box(cx, cy, rx, ry):
        return tuple(v * S for v in (cx - rx, cy - ry, cx + rx, cy + ry))

    def line(points, width=5, fill=(70, 35, 20)):
        pts = [(x * S, y * S) for x, y in points]
        d.line(pts, fill=fill, width=width * S, joint="curve")
        for x, y in (pts[0], pts[-1]):
            r = width * S / 2
            d.ellipse((x - r, y - r, x + r, y + r), fill=fill)

    dark, light = ((190, 25, 25), (255, 90, 60)) if mood == "rage" else ((230, 140, 20), (255, 222, 70))
    d.ellipse(box(60, 60, 48, 48), fill=dark)
    for k in range(1, 13):       # объёмный градиент
        t = k / 12
        color = tuple(int(dark[c] + (light[c] - dark[c]) * t) for c in range(3))
        d.ellipse(box(60 - 9 * t, 60 - 11 * t, 46 - 24 * t, 46 - 24 * t), fill=color)

    ink = (70, 35, 20)
    if mood == "happy":
        for cx in (42, 78):
            d.arc(box(cx, 52, 10, 10), 195, 345, fill=ink, width=5 * S)
        d.chord(box(60, 68, 27, 23 + 2 * wave), 0, 180, fill=ink)
        d.chord(box(60, 80, 14, 9), 0, 180, fill=(235, 80, 100))
    elif mood == "calm":
        for cx in (42,78): d.arc(box(cx,52,10,6),180,355,fill=ink,width=4*S)
        d.arc(box(60,72,20,12),10,170,fill=ink,width=4*S)
    elif mood == "doubt":
        look = 4 * wave
        for cx in (42, 78):
            d.ellipse(box(cx, 52, 10, 11), fill="white")
            d.ellipse(box(cx + look, 52, 5, 6), fill=ink)
        line([(31, 36), (52, 38)])
        line([(68, 32 - 3 * wave), (89, 26 - 3 * wave)])
        line([(42, 83), (58, 80), (78, 74)])
    elif mood == "sad":
        for cx in (42, 78):
            d.ellipse(box(cx, 55, 6, 8 if phase % 1 < 0.9 else 2), fill=ink)
        line([(31, 42), (50, 35)])
        line([(70, 35), (89, 42)])
        d.arc(box(60, 90, 20, 14 + wave), 205, 335, fill=ink, width=5 * S)
    elif mood == "cry":
        line([(31, 41), (50, 34)])
        line([(70, 34), (89, 41)])
        for cx in (42, 78):
            d.arc(box(cx, 59, 11, 9), 200, 340, fill=ink, width=5 * S)
            for k in (0.0, 0.5):  # падающие слёзы
                t = (phase * 2 + k) % 1
                y, r = 60 + 44 * t, 5 + 2 * t
                drop = (80, 180, 255)
                d.ellipse(box(cx, y, r, r), fill=drop)
                d.polygon([(v * S, w * S) for v, w in
                           ((cx - r * 0.9, y - 2), (cx, y - r * 2.2), (cx + r * 0.9, y - 2))], fill=drop)
        d.ellipse(box(60, 85, 13, 11 + 2 * wave), fill=ink)
    else:  # rage
        for cx in (42, 78):
            d.ellipse(box(cx, 56, 10, 9), fill="white")
            d.ellipse(box(cx, 58, 4, 4), fill=(120, 0, 0))
        line([(27, 34), (53, 50)], 8, (50, 0, 0))
        line([(93, 34), (67, 50)], 8, (50, 0, 0))
        d.rounded_rectangle(box(60, 84, 24, 12), radius=8 * S, fill="white", outline=(50, 0, 0), width=4 * S)
        for x in (48, 60, 72):
            line([(x, 73), (x, 95)], 2, (50, 0, 0))
        line([(37, 84), (83, 84)], 2, (50, 0, 0))
        p = 1 + 0.2 * math.sin(phase * 8 * math.pi)   # пульсирующая «венка»
        for dx, dy in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
            line([(94 + dx * 11 * p, 22 + dy * 3 * p), (94 + dx * 3 * p, 22 + dy * 3 * p),
                  (94 + dx * 3 * p, 22 + dy * 11 * p)], 3, (120, 0, 0))

    return img.resize((120, 120), Image.LANCZOS)


PRIVILEGE_STYLE = {
    "vip": {"top": (255, 241, 166), "bottom": (216, 139, 14),
            "edge": (255, 250, 214), "glow": (255, 205, 60), "text": (245, 210, 60)},
    "premium": {"top": (255, 222, 158), "bottom": (226, 92, 14),
                "edge": (255, 240, 204), "glow": (255, 140, 50), "text": (255, 151, 62)},
    "support": {"top": (198, 247, 255), "bottom": (40, 142, 214),
                "edge": (230, 253, 255), "glow": (90, 200, 255), "text": (100, 205, 255)},
}


def privilege_text(kind):
    multiplier = {"vip": 1.4, "support": 1.6, "premium": 2.0}.get(kind, 1)
    label = f"{kind.upper()}  ×{multiplier:g}"
    if kind == "premium":
        label += "  ·  ∞"
    return label


def privilege_color(kind):
    return PRIVILEGE_STYLE.get(kind, {"text": (255, 255, 255)})["text"]


def privilege_badge_position(kind, size=54):
    width = font(21).getlength(privilege_text(kind))
    return int(W - 56 - width - size - 10), 270


def privilege_badge(kind, phase=0.0, size=54):
    """Анимированный объёмный знак: корона VIP, молния Premium или щит Support."""
    style = PRIVILEGE_STYLE.get(kind, PRIVILEGE_STYLE["support"])
    top, bottom = style["top"], style["bottom"]
    edge, glow_color = style["edge"], style["glow"]
    scale = 6
    n = size * scale
    cx = cy = n / 2

    if kind == "vip":
        points = [(8, 78), (8, 26), (28, 46), (50, 14), (72, 46), (92, 26), (92, 78)]
    elif kind == "premium":
        points = [(58, 4), (18, 52), (42, 52), (32, 96), (82, 40), (54, 40)]
    else:
        points = [(50, 4), (92, 18), (86, 58), (50, 96), (14, 58), (8, 18)]

    def P(items):
        return [(x / 100 * n, y / 100 * n) for x, y in items]

    shape_points = P(points)
    mask = Image.new("L", (n, n), 0)
    ImageDraw.Draw(mask).polygon(shape_points, fill=255)

    # мягкое свечение под знаком
    glow_layer = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    ImageDraw.Draw(glow_layer).polygon(shape_points, fill=glow_color + (255,))
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(n * 0.055))

    # объёмная градиентная заливка
    body = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    body.paste(gradient((n, n), top, bottom).convert("RGBA"), (0, 0), mask)
    draw = ImageDraw.Draw(body)
    draw.line(shape_points + [shape_points[0]], fill=edge + (235,), width=max(2, int(n * 0.018)))

    # блик по верхней кромке и мягкая тень по нижней
    inner = [(cx + (x - cx) * 0.80, cy + (y - cy) * 0.80) for x, y in shape_points]
    draw.line(inner + [inner[0]], fill=(255, 255, 255, 70), width=max(1, int(n * 0.008)))
    lower = [(cx + (x - cx) * 0.94, cy + (y - cy) * 0.94) for x, y in shape_points]
    draw.line(lower[-2:] + lower[:2], fill=(80, 30, 0, 55), width=max(1, int(n * 0.01)))

    if kind == "vip":
        draw.line(P([(9, 62), (91, 62)]), fill=(140, 80, 0, 120), width=max(2, int(n * 0.012)))
        for x, y, r in ((16, 18, 8), (50, 8, 9), (84, 18, 8), (28, 70, 5), (50, 72, 6), (72, 70, 5)):
            px, py = P([(x, y)])[0]
            draw.ellipse((px - r * scale / 2, py - r * scale / 2,
                          px + r * scale / 2, py + r * scale / 2),
                         fill=(255, 252, 220, 255), outline=(170, 100, 10, 255))
    elif kind == "premium":
        bolt = P([(55, 16), (30, 51), (45, 51), (39, 80), (70, 39), (53, 39)])
        draw.polygon(bolt, fill=(255, 242, 190, 210))
        draw.line(P([(58, 4), (18, 52), (42, 52), (32, 96), (82, 40), (54, 40), (58, 4)]),
                  fill=(255, 248, 220, 220), width=max(2, int(n * 0.012)))
    else:
        draw.line(P([(50, 10), (50, 88)]), fill=(235, 253, 255, 200), width=max(3, int(n * 0.02)))
        draw.line(P([(16, 44), (50, 52), (84, 44)]), fill=(235, 253, 255, 180), width=max(2, int(n * 0.016)))
        draw.line(P([(50, 20), (22, 30), (18, 54), (50, 86), (82, 54), (78, 30), (50, 20)]),
                  fill=(235, 253, 255, 130), width=max(2, int(n * 0.01)))

    # переливающийся блик
    shine = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    shine_draw = ImageDraw.Draw(shine)
    pos = int((phase * 1.35 % 1.0) * (n * 2)) - n
    shine_draw.polygon([(pos, 0), (pos + n * 0.20, 0), (pos - n * 0.18, n), (pos - n * 0.40, n)],
                       fill=(255, 255, 255, 110))
    shine.putalpha(ImageChops.multiply(shine.getchannel("A"), mask))

    badge = Image.alpha_composite(glow_layer, body)
    badge = Image.alpha_composite(badge, shine)
    badge = badge.rotate(9 * math.sin(phase * math.tau), resample=Image.Resampling.BICUBIC,
                         center=(cx, cy))
    return badge.resize((size, size), Image.Resampling.LANCZOS)


def snowflake(phase):
    """Объёмная вращающаяся снежинка для замороженного отчёта."""
    n = 480
    cx = cy = n / 2
    layer = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    rotation = phase * math.pi / 3

    def point(radius, angle):
        return cx + radius * math.cos(angle), cy + radius * math.sin(angle)

    for k in range(6):
        angle = -math.pi / 2 + k * math.pi / 3 + rotation
        ex, ey = point(205, angle)
        draw.line((cx, cy, ex, ey), fill=(214, 248, 255, 255), width=21)
        draw.line((cx, cy, ex, ey), fill=(96, 176, 236, 255), width=8)
        hx, hy = point(200, angle - 0.035)
        draw.line((cx, cy, hx, hy), fill=(245, 255, 255, 220), width=3)
        for frac, length, width in ((0.30, 64, 14), (0.55, 52, 12), (0.77, 34, 9)):
            bx, by = point(205 * frac, angle)
            for side in (-1, 1):
                branch = angle + side * math.radians(58)
                tx, ty = bx + length * math.cos(branch), by + length * math.sin(branch)
                draw.line((bx, by, tx, ty), fill=(210, 247, 255, 255), width=width)
                draw.line((bx, by, tx, ty), fill=(110, 188, 242, 255), width=max(3, width // 3))
                draw.ellipse((tx - 4, ty - 4, tx + 4, ty + 4), fill=(235, 253, 255, 255))
        tx, ty = point(222, angle)
        draw.polygon([(tx, ty - 17), (tx + 14, ty), (tx, ty + 17), (tx - 14, ty)],
                     fill=(230, 252, 255, 255), outline=(120, 196, 246, 255))

    hexagon = [point(44, -math.pi / 2 + i * math.pi / 3) for i in range(6)]
    draw.polygon(hexagon, fill=(108, 190, 240, 255), outline=(232, 253, 255, 255))
    inner = [point(26, -math.pi / 2 + i * math.pi / 3) for i in range(6)]
    draw.polygon(inner, fill=(214, 248, 255, 255), outline=(120, 196, 246, 255))
    draw.ellipse((cx - 9, cy - 9, cx + 9, cy + 9), fill=(255, 255, 255, 255))

    glow_layer = layer.filter(ImageFilter.GaussianBlur(11))
    tint = Image.new("RGBA", (n, n), (80, 180, 255, 0))
    tint.putalpha(glow_layer.getchannel("A"))
    out = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    out.alpha_composite(tint)
    out.alpha_composite(layer)
    return out.resize((120, 120), Image.Resampling.LANCZOS)


def emblem(kind, phase):
    if kind == 'frozen':
        return snowflake(phase)
    img = Image.new('RGBA', (480, 480), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if kind == 'skull':
        d.ellipse((65, 45, 415, 340), fill=(231, 218, 186), outline=(250, 239, 212), width=12)
        d.rounded_rectangle((118, 250, 362, 410), radius=45, fill=(226, 213, 182))
        for x in (160, 320):
            d.ellipse((x - 52, 175, x + 52, 265), fill=(35, 15, 35))
            glow = int(100 + 100 * abs(math.sin(phase * math.tau)))
            d.ellipse((x - 13, 206, x + 13, 232), fill=(glow, 18, 24))
        d.polygon([(240, 245), (216, 302), (264, 302)], fill=(64, 39, 48))
        d.line((150, 335, 330, 335), fill=(74, 56, 57), width=9)
        for x in (180, 220, 260, 300):
            d.line((x, 335, x, 390), fill=(74, 56, 57), width=8)
        img = img.rotate(6 * math.sin(phase * math.tau), resample=Image.Resampling.BICUBIC)
    return img.resize((120, 120), Image.Resampling.LANCZOS)


# ---------- Карточка ----------
STARS = ((66, 62, 1), (128, 36, 1), (842, 48, 1), (808, 154, 1),
         (54, 214, 1), (846, 302, 1), (92, 436, 1), (760, 438, 1),
         (420, 42, 1), (612, 72, 1), (330, 158, 1), (836, 356, 1))


def sheen(phase):
    """Мягкий переливающийся блик, проходящий по карточке."""
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    band = Image.new("L", (W, H), 0)
    draw = ImageDraw.Draw(band)
    center = int((phase * 1.25 % 1.0) * (W + 420)) - 210
    width = 190
    for x in range(max(0, center - width), min(W, center + width)):
        alpha = int(38 * (1 - abs(x - center) / width))
        if alpha > 0:
            draw.line((x, 0, x, H), fill=alpha)
    band = band.filter(ImageFilter.GaussianBlur(28))
    tint = Image.new("RGBA", (W, H), (188, 150, 255, 0))
    tint.putalpha(band)
    overlay.alpha_composite(tint)
    return overlay


def sparkles(phase):
    """Редкие мерцающие точки, чтобы оформление «переливалось»."""
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for index, (x, y, size) in enumerate(STARS):
        alpha = int(28 + 78 * (0.5 + 0.5 * math.sin(phase * math.tau * 2 + index * 1.7)))
        draw.line((x - size, y, x + size, y), fill=(228, 210, 255, alpha), width=1)
        draw.line((x, y - size, x, y + size), fill=(228, 210, 255, alpha), width=1)
    return overlay


def background(name, rep, thresholds, avatar_bytes, mood, maximum=MAX_REP, privilege=None, messages=0, record=0):
    img = gradient((W, H), (52, 22, 88), (10, 5, 22)).convert("RGBA")
    glow(img, (760, 96), 155, (128, 52, 214), 180)
    glow(img, (30, 470), 190, (90, 28, 154), 150)
    glow(img, (450, 240), 250, (78, 22, 140), 52)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((8, 8, W - 9, H - 9), radius=28, outline=(128, 72, 204, 235), width=2)
    d.rounded_rectangle((14, 14, W - 15, H - 15), radius=24, outline=(72, 38, 120, 160), width=1)

    x = 40
    if avatar_bytes:
        av = Image.open(io.BytesIO(avatar_bytes)).convert("RGB").resize((92, 92), Image.LANCZOS)
        mask = Image.new("L", (92, 92), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, 91, 91), fill=255)
        img.paste(av, (x, 38), mask)
        d.ellipse((x - 4, 34, x + 95, 133), outline=(182, 105, 255, 255), width=3)
        d.arc((x - 10, 28, x + 101, 139), 200, 340, fill=(240, 200, 255, 180), width=2)
        x += 116
    d.text((x, 40), "ОТЧЁТ ОБ АКТИВНОСТИ", font=font(28, "ExtraBold"), fill=(248, 244, 255))
    d.line((x, 80, x + 194, 80), fill=(150, 92, 235, 190), width=2)
    d.text((x, 92), name[:28], font=font(21, "Medium"), fill=(196, 168, 236))

    d.rounded_rectangle((30, 166, W - 30, H - 28), radius=22,
                        fill=(27, 13, 50, 255), outline=(92, 48, 152, 230), width=2)
    d.line((54, 178, W - 54, 178), fill=(150, 95, 230, 90), width=1)

    text_color, light, dark = reputation_colors(rep, maximum)
    d.text((56, 188), f"{int(rep):,}".replace(",", " "), font=font(58, "ExtraBold"), fill=text_color)
    d.text((58, 262), "РЕПУТАЦИЯ", font=font(16, "SemiBold"), fill=(196, 178, 225, 255))
    d.text((W - 56, 194), f"СООБЩЕНИЙ  {messages:,}".replace(",", " "),
           font=font(16, "SemiBold"), fill=(218, 202, 240, 255), anchor="ra")
    d.text((W - 56, 220), f"РЕКОРД  {int(record // 3600)} ч {int(record % 3600 // 60):02d} мин",
           font=font(16, "SemiBold"), fill=(218, 202, 240, 255), anchor="ra")
    if privilege:
        d.text((W - 56, 285), privilege_text(privilege), font=font(21),
               fill=privilege_color(privilege), anchor="ra")

    left, top, right, bottom = BAR
    d.rounded_rectangle((left - 2, top - 2, right + 2, bottom + 2), radius=15,
                        fill=(40, 22, 68, 255), outline=(92, 52, 150, 220), width=1)
    d.rounded_rectangle(BAR, radius=12, fill=(56, 32, 90, 255))
    fill_to = right if privilege == "premium" else left + (right - left) * min(rep, maximum) // max(1, maximum)
    if fill_to > left:
        bar = hgradient((fill_to - left, bottom - top + 1), light, dark).convert("RGBA")
        mask = Image.new("L", bar.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, bar.width - 1, bar.height - 1), radius=11, fill=255)
        img.paste(bar, (left, top), mask)
        gloss = Image.new("RGBA", bar.size, (0, 0, 0, 0))
        ImageDraw.Draw(gloss).rounded_rectangle((2, 2, bar.width - 3, max(4, bar.height // 2)),
                                                radius=7, fill=(255, 255, 255, 62))
        img.alpha_composite(gloss, (left, top))
    if privilege == "premium":
        d.text((right - 12, (top + bottom) // 2), "∞", font=font(18, "Bold"),
               fill=(255, 246, 226, 255), anchor="rm")

    last_label = -1000
    for t in sorted(thresholds or [3000, 5000, 7000, 10000, maximum]):
        px = left + (right - left) * min(t, maximum) // max(1, maximum)
        d.polygon([(px, bottom + 5), (px - 7, bottom + 17), (px + 7, bottom + 17)],
                  fill=(205, 170, 250, 255))
        if px - last_label >= 70:
            label = "∞" if privilege == "premium" and t == maximum else f"{t:,}".replace(",", " ")
            d.text((px, bottom + 24), label, font=font(17, "SemiBold"),
                   fill=(206, 190, 232, 255), anchor="ma")
            last_label = px
    return img


def render(name, rep, thresholds, avatar_bytes=None, maximum=MAX_REP, privilege=None, frozen=False, messages=0, record=0):
    """Возвращает GIF в памяти."""
    mood = mood_for(rep, maximum)
    base = background(name, rep, thresholds, avatar_bytes, mood, maximum, privilege, messages, record)
    tile = server_tile()
    center = ((BAR[0] + BAR[2]) // 2, BAR[1] - 75)
    badge_position = privilege_badge_position(privilege) if privilege else None

    frames = []
    for i in range(FRAMES):
        phase = i / FRAMES
        frame = base.copy()
        frame.alpha_composite(sheen(phase))
        frame.alpha_composite(sparkles(phase))

        logo_glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        glow(logo_glow, (760, 100), 125, (130, 60, 220), int(48 + 22 * math.sin(phase * math.tau)))
        frame.alpha_composite(logo_glow)
        draw_3d(frame, tile, phase)

        if badge_position:
            frame.alpha_composite(privilege_badge(privilege, phase), badge_position)

        if scaled_rep(rep, maximum) <= 350:
            pulse = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            glow(pulse, (150, 218), 92, (255, 45, 45), int(20 + 20 * math.sin(phase * math.tau)))
            frame.alpha_composite(pulse)

        face = emoji("frozen" if frozen else mood[1], phase)
        dx = dy = 0
        if mood[1] == "rage" and not frozen:
            dx, dy = (-4, 1, 4, -1)[i % 4], (1, -2)[i % 2]
        elif mood[1] == "happy" and not frozen:
            dy = -int(7 * abs(math.sin(phase * 2 * math.pi)))
        frame.alpha_composite(face, (center[0] - 60 + dx, center[1] - 60 + dy))
        frames.append(frame)

    # общая палитра на все кадры, чтобы фон не мерцал
    sheet = Image.new("RGB", (W, H * 4))
    for n, i in enumerate((0, 5, 12, 18)):
        sheet.paste(frames[i], (0, H * n))
    palette = sheet.quantize(colors=255, method=Image.Quantize.MEDIANCUT)
    frames = [f.convert("RGB").quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]

    buf = io.BytesIO()
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:], duration=DURATION, loop=0)
    buf.seek(0)
    return buf


def render_png(name, rep, thresholds, avatar_bytes=None, maximum=MAX_REP, privilege=None, frozen=False, messages=0, record=0):
    mood = mood_for(rep, maximum)
    frame = background(name, rep, thresholds, avatar_bytes, mood, maximum, privilege, messages, record)
    frame.alpha_composite(sheen(0.35))
    frame.alpha_composite(sparkles(0.35))
    draw_3d(frame, server_tile(), 0)
    if privilege:
        frame.alpha_composite(privilege_badge(privilege, 0), privilege_badge_position(privilege))
    face = emoji('frozen' if frozen else mood[1], 0)
    center = ((BAR[0] + BAR[2]) // 2, BAR[1] - 75)
    frame.alpha_composite(face, (center[0] - 60, center[1] - 60))
    buf = io.BytesIO()
    frame.save(buf, 'PNG')
    buf.seek(0)
    return buf
