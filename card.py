"""Анимированная карточка репутации: фиолетовый фон, статичный 3D-логотип,
объёмные знаки привилегий и полоска, цвет которой совпадает с цветом цифр
репутации."""
import base64
import functools
import io
import json
import logging
import math
import os

from PIL import Image, ImageDraw, ImageFilter, ImageFont

log = logging.getLogger("activebot.card")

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


def display_rep(rep, maximum=MAX_REP, privilege=None):
    """Premium показывает полную шкалу и весёлое настроение независимо от фактической репутации."""
    return maximum if privilege == "premium" else rep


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


# ---------- 3D-корона VIP из Blockbench-модели ----------
CROWN_PATH = os.path.join(HERE, "assets", "vip_crown.bbmodel")
CROWN_FACES = {
    "north": ([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], (0, 0, -1)),
    "south": ([(1, 0, 1), (0, 0, 1), (0, 1, 1), (1, 1, 1)], (0, 0, 1)),
    "west":  ([(0, 0, 1), (0, 0, 0), (0, 1, 0), (0, 1, 1)], (-1, 0, 0)),
    "east":  ([(1, 0, 0), (1, 0, 1), (1, 1, 1), (1, 1, 0)], (1, 0, 0)),
    "up":    ([(0, 1, 0), (1, 1, 0), (1, 1, 1), (0, 1, 1)], (0, 1, 0)),
    "down":  ([(0, 0, 1), (1, 0, 1), (1, 0, 0), (0, 0, 0)], (0, -1, 0)),
}
CROWN_SHADE = {"up": 1.22, "down": 0.60, "north": 1.02, "south": 0.88,
               "east": 0.94, "west": 0.78}


def _uv_color(texture, uv):
    """Средний цвет UV-области текстуры — им заливается грань куба."""
    u1, v1, u2, v2 = uv
    tw, th = texture.size
    x1 = max(0, min(tw, int(round(min(u1, u2)))))
    x2 = max(0, min(tw, int(round(max(u1, u2)))))
    y1 = max(0, min(th, int(round(min(v1, v2)))))
    y2 = max(0, min(th, int(round(max(v1, v2)))))
    if x2 <= x1 or y2 <= y1:
        return (217, 138, 28, 255)
    crop = texture.crop((x1, y1, x2, y2))
    # get_flattened_data() есть в Pillow 12, getdata() — во всех поддерживаемых версиях.
    source = crop.get_flattened_data() if hasattr(crop, "get_flattened_data") else crop.getdata()
    pixels = [p for p in source if p[3] > 10]
    if not pixels:
        return (217, 138, 28, 255)
    count = len(pixels)
    return tuple(sum(p[c] for p in pixels) // count for c in range(4))


@functools.lru_cache(maxsize=1)
def crown_model():
    """Кубы, повороты и цвета граней 3D-короны из assets/vip_crown.bbmodel."""
    try:
        with open(CROWN_PATH, encoding="utf-8") as handle:
            data = json.load(handle)
        texture = None
        for item in data.get("textures", []):
            source = item.get("source", "")
            if source.startswith("data:"):
                raw = base64.b64decode(source.split(",", 1)[1])
                texture = Image.open(io.BytesIO(raw)).convert("RGBA")
                break
        if texture is None:
            texture = Image.new("RGBA", (16, 16), (217, 138, 28, 255))
        cubes = []
        for element in data.get("elements", []):
            x1, y1, z1 = element["from"]
            x2, y2, z2 = element["to"]
            origin = element.get("origin", (0, 0, 0))
            rotation = element.get("rotation", (0, 0, 0))
            yaw = rotation[1] if len(rotation) > 1 else 0
            for key, (points, normal) in CROWN_FACES.items():
                face = element.get("faces", {}).get(key)
                if not face:
                    continue
                color = _uv_color(texture, face["uv"])
                shade = CROWN_SHADE[key]
                color = (min(255, int(color[0] * shade)), min(255, int(color[1] * shade)),
                         min(255, int(color[2] * shade)), color[3])
                cubes.append((x1, y1, z1, x2, y2, z2, origin, yaw, points, normal, color))
        return cubes
    except Exception:  # битая или отсутствующая модель не должна ломать отчёт
        log.exception("Не удалось прочитать 3D-модель короны")
        return []


def _rotate_crown_y(point, degrees, origin=(0, 0, 0)):
    x, y, z = point
    ox, oy, oz = origin
    angle = math.radians(degrees)
    cos, sin = math.cos(angle), math.sin(angle)
    x, z = x - ox, z - oz
    return ox + x * cos - z * sin, y, oz + x * sin + z * cos


def _rotate_crown_vector(vector, degrees):
    x, y, z = vector
    angle = math.radians(degrees)
    cos, sin = math.cos(angle), math.sin(angle)
    return x * cos - z * sin, y, x * sin + z * cos


def _crown_project(point, yaw, pitch):
    x, y, z = point
    angle = math.radians(yaw)
    cos, sin = math.cos(angle), math.sin(angle)
    x, z = x * cos - z * sin, x * sin + z * cos
    angle = math.radians(pitch)
    cos, sin = math.cos(angle), math.sin(angle)
    return x, y * cos - z * sin, y * sin + z * cos


@functools.lru_cache(maxsize=96)
def crown_frame(index, size=58, pitch=-2.0, yaw_base=22.0, zoom=0.98):
    """Один кадр короны: медленный поворот вокруг вертикали и лёгкое покачивание."""
    cubes = crown_model()
    if not cubes:
        return Image.new("RGBA", (size, size), (0, 0, 0, 0))
    yaw = yaw_base + 8.0 * math.sin(index / FRAMES * math.tau)
    faces = []
    for x1, y1, z1, x2, y2, z2, origin, rot, points, normal, color in cubes:
        view_normal = _crown_project(
            _rotate_crown_vector(normal, rot) if rot else normal, yaw, pitch)
        if view_normal[2] >= -0.001:
            continue
        corners = []
        for fx, fy, fz in points:
            point = (x2 if fx else x1, y2 if fy else y1, z2 if fz else z1)
            if rot:
                point = _rotate_crown_y(point, rot, origin)
            corners.append(_crown_project(point, yaw, pitch))
        depth = sum(p[2] for p in corners) / 4
        faces.append((depth, corners, color))
    if not faces:
        return Image.new("RGBA", (size, size), (0, 0, 0, 0))
    xs = [p[0] for _, corners, _ in faces for p in corners]
    ys = [p[1] for _, corners, _ in faces for p in corners]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    hi = size * 4
    scale = (hi * zoom) / max(max_x - min_x, max_y - min_y, 0.001)
    offset_x = hi / 2 - (min_x + max_x) / 2 * scale
    offset_y = hi / 2 + (min_y + max_y) / 2 * scale

    def screen(point):
        return point[0] * scale + offset_x, -point[1] * scale + offset_y

    faces.sort(key=lambda item: item[0], reverse=True)
    canvas = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    for _, corners, color in faces:
        draw.polygon([screen(p) for p in corners], fill=color,
                     outline=(52, 32, 4, 70), width=max(1, hi // 220))
    return canvas.resize((size, size), Image.Resampling.LANCZOS)


@functools.lru_cache(maxsize=8)
def emerald_asset(size):
    """Пиксельный изумруд из assets/emerald.png, очищенный от белого фона."""
    path = os.path.join(HERE, "assets", "emerald.png")
    try:
        image = Image.open(path).convert("RGBA")
    except OSError:
        return Image.new("RGBA", size, (0, 0, 0, 0))
    image.thumbnail(size, Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    canvas.alpha_composite(image, ((size[0] - image.width) // 2,
                                   (size[1] - image.height) // 2))
    return canvas


@functools.lru_cache(maxsize=8)
def money_face_asset(size):
    """Смайлик «деньги» для центра карточки Premium (assets/money_face.png)."""
    path = os.path.join(HERE, "assets", "money_face.png")
    try:
        image = Image.open(path).convert("RGBA")
    except OSError:
        return Image.new("RGBA", size, (0, 0, 0, 0))
    image = image.resize(size, Image.Resampling.LANCZOS)
    return image


@functools.lru_cache(maxsize=1)
def shield_sheet():
    """Готовые кадры 3D-щита Support (assets/shield_frames.png)."""
    path = os.path.join(HERE, "assets", "shield_frames.png")
    try:
        return Image.open(path).convert("RGBA")
    except OSError:
        log.exception("Не удалось прочитать кадры 3D-щита")
        return None


@functools.lru_cache(maxsize=96)
def shield_frame(index, size=58):
    sheet = shield_sheet()
    if sheet is None or sheet.height <= 0:
        return Image.new("RGBA", (size, size), (0, 0, 0, 0))
    count = max(1, sheet.width // sheet.height)
    frame_width = sheet.width // count
    index %= count
    crop = sheet.crop((index * frame_width, 0, (index + 1) * frame_width, sheet.height))
    return crop.resize((size, size), Image.Resampling.LANCZOS)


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


def draw_3d(frame, tile, phase=0.0):
    """Ставит логотип на фиксированное место и больше не вращает его."""
    face = tile.resize((150, 150), Image.LANCZOS)
    side = side_of(face, (102, 44, 172))
    x = 760 - 75
    y = 24
    for d in range(14, 0, -1):
        frame.alpha_composite(side, (x + d, y + d // 6))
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
    "premium": {"top": (168, 255, 212), "bottom": (4, 138, 92),
                "edge": (214, 255, 234), "glow": (36, 220, 150), "text": (78, 232, 170)},
    "support": {"top": (198, 247, 255), "bottom": (40, 142, 214),
                "edge": (230, 253, 255), "glow": (90, 200, 255), "text": (100, 205, 255)},
}


def privilege_text(kind):
    label = kind.upper()
    if kind != "premium":
        multiplier = {"vip": 1.4, "support": 1.6}.get(kind, 1)
        label += f" ×{multiplier:g}"
    return label


def privilege_color(kind):
    return PRIVILEGE_STYLE.get(kind, {"text": (255, 255, 255)})["text"]


BADGE_SIZE = {"vip": (72, 72), "premium": (64, 78), "support": (72, 72)}


def privilege_badge_size(kind):
    return BADGE_SIZE.get(kind, (54, 54))


def privilege_layout(kind):
    """Единая геометрия плашки привилегии: иконка + подпись."""
    text_width = int(font(21).getlength(privilege_text(kind)))
    icon_w, icon_h = privilege_badge_size(kind)
    pad_left, gap, pad_right = 14, 10, 16
    width = pad_left + icon_w + gap + text_width + pad_right
    height = max(icon_h + 12, 66)
    return W - 46 - width, 258, width, height, icon_w, icon_h


def privilege_badge_position(kind):
    x, y, _, height, _, icon_h = privilege_layout(kind)
    return x + 14, y + (height - icon_h) // 2


def privilege_badge(kind, phase=0.0):
    """Живые знаки привилегий: 3D-корона VIP, изумруд Premium и 3D-щит Support."""
    icon_w, icon_h = privilege_badge_size(kind)
    pulse = 0.5 + 0.5 * math.sin(phase * math.tau)
    canvas = Image.new("RGBA", (icon_w, icon_h), (0, 0, 0, 0))

    if kind == "vip":
        halo = Image.new("RGBA", (icon_w, icon_h), (0, 0, 0, 0))
        ImageDraw.Draw(halo).ellipse((4, 8, icon_w - 4, icon_h - 6),
                                     fill=(255, 205, 60, int(28 + 30 * pulse)))
        canvas.alpha_composite(halo.filter(ImageFilter.GaussianBlur(7)))
        index = int(round(phase * FRAMES)) % FRAMES
        bob = int(round(1.5 * math.sin(phase * math.tau)))
        canvas.alpha_composite(crown_frame(index, icon_w), (0, bob))
        return canvas

    if kind == "premium":
        halo = Image.new("RGBA", (icon_w, icon_h), (0, 0, 0, 0))
        ImageDraw.Draw(halo).ellipse((5, 7, icon_w - 5, icon_h - 7),
                                     fill=(36, 220, 150, int(30 + 36 * pulse)))
        canvas.alpha_composite(halo.filter(ImageFilter.GaussianBlur(8)))
        emerald = emerald_asset((50, 62))
        scale = 1.0 + 0.035 * math.sin(phase * math.tau)
        emerald = emerald.resize((max(1, int(emerald.width * scale)),
                                  max(1, int(emerald.height * scale))),
                                 Image.Resampling.LANCZOS)
        float_y = int(round(2 * math.sin(phase * math.tau)))
        canvas.alpha_composite(emerald, ((icon_w - emerald.width) // 2,
                                         (icon_h - emerald.height) // 2 + float_y))
        return canvas

    # Support — 3D-щит из Blockbench-модели (кадры запечены в shield_frames.png).
    style = PRIVILEGE_STYLE["support"]
    halo = Image.new("RGBA", (icon_w, icon_h), (0, 0, 0, 0))
    ImageDraw.Draw(halo).ellipse((5, 6, icon_w - 5, icon_h - 6),
                                 fill=style["glow"] + (int(24 + 30 * pulse),))
    canvas.alpha_composite(halo.filter(ImageFilter.GaussianBlur(7)))
    index = int(round(phase * FRAMES)) % FRAMES
    bob = int(round(1.5 * math.sin(phase * math.tau)))
    canvas.alpha_composite(shield_frame(index, icon_w), (0, bob))
    return canvas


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
def background(name, rep, thresholds, avatar_bytes, mood, maximum=MAX_REP, privilege=None, messages=0, record=0):
    img = gradient((W, H), (52, 22, 88), (10, 5, 22)).convert("RGBA")
    glow(img, (760, 96), 155, (128, 52, 214), 180)
    glow(img, (30, 470), 190, (90, 28, 154), 150)
    glow(img, (450, 240), 250, (78, 22, 140), 52)
    d = ImageDraw.Draw(img)
    accent = privilege_color(privilege) if privilege else (150, 92, 235)
    d.rounded_rectangle((8, 8, W - 9, H - 9), radius=28,
                        outline=accent + (210,), width=2)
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
    d.line((x, 80, x + 194, 80), fill=accent + (190,), width=2)
    d.text((x, 92), name[:28], font=font(21, "Medium"), fill=(196, 168, 236))

    d.rounded_rectangle((30, 166, W - 30, H - 28), radius=22,
                        fill=(27, 13, 50, 255), outline=accent + (215,), width=2)
    d.line((54, 178, W - 54, 178), fill=accent + (95,), width=1)
    # мягкая цветная полоска-акцент под шапкой
    d.rounded_rectangle((54, 183, 214, 186), radius=2, fill=accent + (150,))

    text_color, light, dark = reputation_colors(display_rep(rep, maximum, privilege), maximum)
    if privilege == "premium":
        d.text((54, 180), "∞", font=font(70, "ExtraBold"), fill=privilege_color("premium"))
    else:
        d.text((56, 188), f"{int(rep):,}".replace(",", " "), font=font(58, "ExtraBold"), fill=text_color)
    d.text((58, 262), "РЕПУТАЦИЯ", font=font(16, "SemiBold"), fill=(196, 178, 225, 255))
    d.text((W - 56, 194), f"СООБЩЕНИЙ  {messages:,}".replace(",", " "),
           font=font(16, "SemiBold"), fill=(218, 202, 240, 255), anchor="ra")
    d.text((W - 56, 220), f"РЕКОРД  {int(record // 3600)} ч {int(record % 3600 // 60):02d} мин",
           font=font(16, "SemiBold"), fill=(218, 202, 240, 255), anchor="ra")
    if privilege:
        px, py, pw, ph, icon_w, icon_h = privilege_layout(privilege)
        d.rounded_rectangle((px, py, px + pw, py + ph), radius=18,
                            fill=(38, 21, 64, 240), outline=accent + (140,), width=2)
        d.text((px + 14 + icon_w + 10, py + ph // 2), privilege_text(privilege),
               font=font(21), fill=accent, anchor="lm")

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
    if privilege == "premium":
        d.text((right - 12, (top + bottom) // 2), "∞", font=font(18, "Bold"),
               fill=(196, 255, 226, 255), anchor="rm")

    last_label = -1000
    for t in sorted(thresholds or [3000, 5000, 7000, 10000, maximum]):
        px = left + (right - left) * min(t, maximum) // max(1, maximum)
        d.polygon([(px, bottom + 5), (px - 7, bottom + 17), (px + 7, bottom + 17)],
                  fill=(205, 170, 250, 255))
        if px - last_label >= 70:
            label = "∞" if privilege == "premium" and t == maximum else f"{t:,}".replace(",", " ")
            label_font = font(17, "SemiBold")
            text_width = label_font.getlength(label)
            label_x, anchor = px, "ma"
            # Крайние подписи прижимаем к шкале, чтобы «15 000» не выходило за рамку.
            if px + text_width / 2 > right:
                label_x, anchor = right, "ra"
            elif px - text_width / 2 < left:
                label_x, anchor = left, "la"
            d.text((label_x, bottom + 24), label, font=label_font,
                   fill=(206, 190, 232, 255), anchor=anchor)
            last_label = px
    return img


def render(name, rep, thresholds, avatar_bytes=None, maximum=MAX_REP, privilege=None, frozen=False, messages=0, record=0):
    """Возвращает GIF в памяти."""
    mood = mood_for(display_rep(rep, maximum, privilege), maximum)
    base = background(name, rep, thresholds, avatar_bytes, mood, maximum, privilege, messages, record)
    tile = server_tile()
    center = ((BAR[0] + BAR[2]) // 2, BAR[1] - 75)
    badge_position = privilege_badge_position(privilege) if privilege else None

    frames = []
    for i in range(FRAMES):
        phase = i / FRAMES
        frame = base.copy()
        draw_3d(frame, tile)

        if badge_position:
            frame.alpha_composite(privilege_badge(privilege, phase), badge_position)

        if scaled_rep(display_rep(rep, maximum, privilege), maximum) <= 350:
            pulse = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            glow(pulse, (150, 218), 92, (255, 45, 45), int(20 + 20 * math.sin(phase * math.tau)))
            frame.alpha_composite(pulse)

        if privilege == "premium" and not frozen:
            # Смайлик «деньги» занимает место настроения в центре карточки.
            face = money_face_asset((120, 120))
            scale = 1.0 + 0.035 * math.sin(phase * math.tau)
            if scale != 1.0:
                face = face.resize((max(1, int(face.width * scale)),
                                    max(1, int(face.height * scale))),
                                   Image.Resampling.LANCZOS)
            dy = int(round(2 * math.sin(phase * math.tau)))
            frame.alpha_composite(face, (center[0] - face.width // 2,
                                         center[1] - face.height // 2 + dy))
        else:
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
    mood = mood_for(display_rep(rep, maximum, privilege), maximum)
    frame = background(name, rep, thresholds, avatar_bytes, mood, maximum, privilege, messages, record)
    draw_3d(frame, server_tile())
    if privilege:
        frame.alpha_composite(privilege_badge(privilege, 0), privilege_badge_position(privilege))
    center = ((BAR[0] + BAR[2]) // 2, BAR[1] - 75)
    if privilege == "premium" and not frozen:
        face = money_face_asset((120, 120))
        frame.alpha_composite(face, (center[0] - 60, center[1] - 60))
    else:
        face = emoji('frozen' if frozen else mood[1], 0)
        frame.alpha_composite(face, (center[0] - 60, center[1] - 60))
    buf = io.BytesIO()
    frame.save(buf, 'PNG')
    buf.seek(0)
    return buf
