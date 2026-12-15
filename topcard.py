"""Графическая панель рейтинга /act top.

Одна PNG-карточка на выбранную категорию: шапка сервера, подиум ТОП-3,
список мест, личная позиция и блок наград. Кнопки остаются живыми
Discord-компонентами и в изображение не встраиваются.
"""
import functools
import io
import math
import os

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from card import font as _font


W = 1200
M = 48
BG_TOP = (18, 15, 32)
BG_BOTTOM = (31, 23, 54)
CARD_TOP = (40, 33, 64)
CARD_BOTTOM = (30, 25, 48)
TEXT = (247, 244, 255)
MUTED = (174, 162, 202)
DIM = (132, 121, 160)
WHITE = (255, 255, 255)
VOICE = (94, 231, 240)
TEXT_ACCENT = (181, 124, 255)
GOLD = (255, 203, 84)
SILVER = (198, 208, 226)
BRONZE = (219, 148, 98)
GREEN = (120, 235, 160)
MEDALS = {1: GOLD, 2: SILVER, 3: BRONZE}

MONTHS = {
    1: 'января', 2: 'февраля', 3: 'марта', 4: 'апреля', 5: 'мая', 6: 'июня',
    7: 'июля', 8: 'августа', 9: 'сентября', 10: 'октября', 11: 'ноября', 12: 'декабря',
}
MONTHS_NOM = {
    1: 'Январь', 2: 'Февраль', 3: 'Март', 4: 'Апрель', 5: 'Май', 6: 'Июнь',
    7: 'Июль', 8: 'Август', 9: 'Сентябрь', 10: 'Октябрь', 11: 'Ноябрь', 12: 'Декабрь',
}


@functools.lru_cache(maxsize=64)
def font(size, style='Bold'):
    return _font(size, style)


def accent_for(category):
    return VOICE if category == 'voice' else TEXT_ACCENT


def period_name(period_type):
    return 'недельный' if period_type == 'week' else 'месячный'


def date_range(period_type, start, end):
    """Человеческий диапазон: 8–14 декабря 2026 или Декабрь 2026."""
    if period_type == 'month':
        return f'{MONTHS_NOM[start.month]} {start.year}'
    if start.month == end.month:
        return f'{start.day}–{end.day} {MONTHS[start.month]} {start.year}'
    if start.year == end.year:
        return f'{start.day} {MONTHS[start.month]} — {end.day} {MONTHS[end.month]} {start.year}'
    return (f'{start.day} {MONTHS[start.month]} {start.year} — '
            f'{end.day} {MONTHS[end.month]} {end.year}')


def compact_time(seconds):
    seconds = max(0, int(round(seconds or 0)))
    hours, rest = divmod(seconds, 3600)
    minutes = rest // 60
    if hours:
        return f'{hours} ч {minutes:02d} мин'
    return f'{minutes} мин'


def score_text(category, score):
    if category == 'voice':
        return compact_time(score)
    value = f'{int(score):,}'.replace(',', ' ')
    tail = 'сообщение' if int(score) % 10 == 1 and int(score) % 100 != 11 else (
        'сообщения' if 2 <= int(score) % 10 <= 4 and not 12 <= int(score) % 100 <= 14 else 'сообщений')
    return f'{value} {tail}'


def short_score(category, score):
    if category == 'voice':
        return compact_time(score)
    return f'{int(score):,}'.replace(',', ' ')


def initials(name):
    parts = [part for part in str(name or '').replace('_', ' ').split() if part]
    if not parts:
        return '?'
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[1][0]).upper()


def _vertical_gradient(size, top, bottom):
    width, height = size
    base = Image.new('RGB', (max(1, width), 1))
    pixels = base.load()
    for x in range(max(1, width)):
        t = x / max(1, width - 1)
        pixels[x, 0] = tuple(round(top[c] + (bottom[c] - top[c]) * t) for c in range(3))
    strip = base.transpose(Image.Transpose.ROTATE_90)
    return strip.resize((max(1, width), max(1, height)), Image.Resampling.BILINEAR)


def _rounded_mask(size, radius):
    mask = Image.new('L', size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1),
                                           radius=radius, fill=255)
    return mask


def _panel(image, box, radius, top=None, bottom=None, outline=None, width=1):
    x1, y1, x2, y2 = box
    size = (max(1, x2 - x1), max(1, y2 - y1))
    layer = Image.new('RGBA', size, (0, 0, 0, 0))
    if top is not None:
        grad = _vertical_gradient(size, top, bottom or top).convert('RGBA')
        layer.paste(grad, (0, 0), _rounded_mask(size, radius))
    else:
        layer.paste((0, 0, 0, 0), (0, 0))
    draw = ImageDraw.Draw(layer)
    if outline:
        draw.rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius=radius,
                               outline=outline, width=width)
    image.alpha_composite(layer, (x1, y1))


def _fit(draw, text, fnt, max_width):
    text = str(text)
    if draw.textlength(text, font=fnt) <= max_width:
        return text
    suffix = '…'
    while text and draw.textlength(text + suffix, font=fnt) > max_width:
        text = text[:-1]
    return text + suffix


def _avatar(data, size, accent, name='?'):
    picture = None
    if data:
        try:
            picture = Image.open(io.BytesIO(data)).convert('RGB')
            picture = ImageOps.fit(picture, (size, size), method=Image.Resampling.LANCZOS)
        except (OSError, ValueError):
            picture = None
    if picture is None:
        picture = Image.new('RGB', (size, size), (38, 31, 58))
        draw = ImageDraw.Draw(picture)
        draw.ellipse((0, 0, size - 1, size - 1), fill=(47, 39, 72))
        draw.text((size // 2, size // 2), initials(name), font=font(max(12, size // 3), 'ExtraBold'),
                  fill=accent, anchor='mm')
    mask = Image.new('L', (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    canvas = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    canvas.paste(picture, (0, 0), mask)
    return canvas


def _ring(draw, cx, cy, radius, color, width=2):
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius),
                 outline=color, width=width)


def _mic_icon(draw, cx, cy, size, color):
    w = size * 0.42
    h = size * 0.62
    draw.rounded_rectangle((cx - w / 2, cy - h / 2, cx + w / 2, cy + h * 0.18),
                           radius=w / 2, outline=color, width=2)
    draw.arc((cx - w, cy - h * 0.08, cx + w, cy + h * 0.62), 0, 180, fill=color, width=2)
    draw.line((cx, cy + h * 0.62, cx, cy + h * 0.86), fill=color, width=2)
    draw.line((cx - w * 0.5, cy + h * 0.86, cx + w * 0.5, cy + h * 0.86), fill=color, width=2)


def _chat_icon(draw, cx, cy, size, color):
    w = size * 0.9
    h = size * 0.68
    draw.rounded_rectangle((cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 3),
                           radius=size * 0.16, outline=color, width=2)
    draw.polygon([(cx - w * 0.22, cy + h / 3), (cx - w * 0.05, cy + h / 3),
                  (cx - w * 0.18, cy + h * 0.62)], fill=color)


def _medal(draw, cx, cy, radius, color, number):
    ribbon = (max(0, color[0] - 35), max(0, color[1] - 35), max(0, color[2] - 35))
    draw.polygon([(cx - radius * 0.62, cy - radius * 1.65),
                  (cx - radius * 0.12, cy - radius * 0.65),
                  (cx - radius * 0.92, cy - radius * 0.55)], fill=ribbon)
    draw.polygon([(cx + radius * 0.62, cy - radius * 1.65),
                  (cx + radius * 0.12, cy - radius * 0.65),
                  (cx + radius * 0.92, cy - radius * 0.55)], fill=ribbon)
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius),
                 fill=color, outline=(255, 255, 255, 230), width=2)
    draw.text((cx, cy + 1), str(number), font=font(max(12, int(radius * 1.15)), 'ExtraBold'),
              fill=(48, 34, 14), anchor='mm')


def _trophy(draw, cx, cy, size, color):
    draw.rounded_rectangle((cx - size * 0.42, cy - size * 0.52,
                            cx + size * 0.42, cy + size * 0.06),
                           radius=size * 0.18, fill=color)
    draw.arc((cx - size * 0.72, cy - size * 0.48, cx - size * 0.24, cy + size * 0.06),
             90, 270, fill=color, width=max(2, int(size * 0.1)))
    draw.arc((cx + size * 0.24, cy - size * 0.48, cx + size * 0.72, cy + size * 0.06),
             270, 90, fill=color, width=max(2, int(size * 0.1)))
    draw.rectangle((cx - size * 0.08, cy + size * 0.06, cx + size * 0.08, cy + size * 0.38),
                   fill=color)
    draw.rounded_rectangle((cx - size * 0.34, cy + size * 0.38,
                            cx + size * 0.34, cy + size * 0.54),
                           radius=size * 0.05, fill=color)


def _background(height):
    image = Image.new('RGBA', (W, height), (0, 0, 0, 0))
    gradient = _vertical_gradient((W, height), BG_TOP, BG_BOTTOM).convert('RGBA')
    image.paste(gradient, (0, 0), _rounded_mask((W, height), 30))

    glow = Image.new('RGBA', (W, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((-240, -420, 700, 380), fill=(94, 231, 240, 22))
    gd.ellipse((W - 680, -460, W + 200, 320), fill=(181, 124, 255, 24))
    image.alpha_composite(glow.filter(ImageFilter.GaussianBlur(150)))

    border = Image.new('RGBA', (W, height), (0, 0, 0, 0))
    ImageDraw.Draw(border).rounded_rectangle((1, 1, W - 2, height - 2), radius=30,
                                             outline=(94, 231, 240, 42), width=1)
    image.alpha_composite(border)
    return image


def _header(image, draw, guild_name, guild_icon, category, period_type, start, end, zone):
    accent = accent_for(category)
    icon = _avatar(guild_icon, 82, accent, guild_name or 'N')
    image.alpha_composite(icon, (M, 42))
    _ring(draw, M + 41, 83, 42, accent + (150,), 2)

    name = _fit(draw, guild_name or 'Discord', font(32, 'Bold'), 620)
    draw.text((M + 104, 44), name, font=font(32, 'Bold'), fill=TEXT)
    draw.text((M + 104, 86), 'ActiveBot • Nexoria', font=font(18, 'Medium'), fill=MUTED)

    label = 'ГОЛОСОВОЙ ЧАТ' if category == 'voice' else 'ПИСЬМЕННЫЙ ЧАТ'
    pill_w, pill_h = 252, 46
    pill_x, pill_y = W - M - pill_w, 54
    _panel(image, (pill_x, pill_y, pill_x + pill_w, pill_y + pill_h), 23,
           top=(38, 48, 68) if category == 'voice' else (53, 40, 76),
           bottom=(31, 35, 55) if category == 'voice' else (43, 32, 62),
           outline=accent + (150,), width=2)
    if category == 'voice':
        _mic_icon(draw, pill_x + 28, pill_y + 23, 22, accent)
    else:
        _chat_icon(draw, pill_x + 28, pill_y + 23, 22, accent)
    draw.text((pill_x + 50, pill_y + 23), label, font=font(16, 'Bold'),
              fill=accent, anchor='lm')

    draw.text((M, 156), 'РЕЙТИНГ АКТИВНОСТИ', font=font(58, 'ExtraBold'), fill=TEXT)
    subtitle = f'{(guild_name or "NEXORIA").upper()} • {period_name(period_type).upper()} РЕЙТИНГ'
    draw.text((M, 232), _fit(draw, subtitle, font(21, 'Bold'), W - 2 * M),
              font=font(21, 'Bold'), fill=(206, 192, 236))
    dates = f'{date_range(period_type, start, end)} • {zone}'
    draw.text((M, 266), _fit(draw, dates, font(19, 'Medium'), W - 2 * M),
              font=font(19, 'Medium'), fill=accent)


def _podium_card(image, draw, box, entry, place, accent):
    x1, y1, x2, y2 = box
    color = MEDALS[place]
    top = (59, 48, 35) if place == 1 else ((44, 49, 64) if place == 2 else (54, 40, 34))
    bottom = (41, 34, 29) if place == 1 else ((33, 37, 49) if place == 2 else (38, 30, 28))
    _panel(image, box, 22, top=top, bottom=bottom, outline=color + (150,), width=2)
    draw.rounded_rectangle((x1, y1, x2, y1 + 6), radius=3, fill=color)
    draw.rounded_rectangle((x1, y1 + 6, x2, y1 + 12), radius=0, fill=color)

    center = (x1 + x2) // 2
    avatar_size = 116 if place == 1 else 90
    avatar_y = y1 + (34 if place == 1 else 30)
    avatar = _avatar(entry.get('avatar'), avatar_size, color, entry.get('name'))
    image.alpha_composite(avatar, (center - avatar_size // 2, avatar_y))
    _ring(draw, center, avatar_y + avatar_size // 2, avatar_size // 2 + 3, color, 3)
    _medal(draw, center + avatar_size // 2 - 5, avatar_y + avatar_size - 7,
           15 if place == 1 else 13, color, place)

    text_y = avatar_y + avatar_size + (16 if place == 1 else 12)
    draw.text((center, text_y), f'{place} МЕСТО', font=font(19, 'ExtraBold'),
              fill=color, anchor='ma')
    name = _fit(draw, entry.get('name') or 'Участник', font(22 if place == 1 else 19, 'Bold'),
                x2 - x1 - 30)
    draw.text((center, text_y + 30), name, font=font(22 if place == 1 else 19, 'Bold'),
              fill=TEXT, anchor='ma')
    score = _fit(draw, entry.get('score_text') or '', font(20 if place == 1 else 18, 'Medium'),
                 x2 - x1 - 30)
    draw.text((center, text_y + (57 if place == 1 else 54)), score,
              font=font(20 if place == 1 else 18, 'Medium'), fill=accent, anchor='ma')


def _awards_block(image, draw, y, period_type, category, awards):
    if not awards:
        return y
    accent = accent_for(category)
    rows = []
    for place, points in enumerate(awards[:3], 1):
        if points:
            rows.append((place, points))
    if not rows:
        return y
    height = 74 + len(rows) * 54 + 12
    _panel(image, (M, y, W - M, y + height), 20,
           top=(35, 30, 53), bottom=(28, 24, 43), outline=(104, 92, 138, 120), width=1)
    _trophy(draw, M + 40, y + 36, 30, GOLD)
    title = 'Награды текущей недели' if period_type == 'week' else 'Награды текущего месяца'
    draw.text((M + 68, y + 36), title, font=font(23, 'Bold'), fill=TEXT, anchor='lm')

    row_y = y + 66
    for place, points in rows:
        color = MEDALS[place]
        _medal(draw, M + 42, row_y + 24, 13, color, place)
        draw.text((M + 68, row_y + 24), f'{place} место', font=font(20, 'Medium'),
                  fill=(224, 216, 240), anchor='lm')
        pill_w, pill_h = 194, 34
        pill_x = W - M - 26 - pill_w
        fill = (39, 84, 57) if place == 1 else (49, 60, 104)
        border = (86, 190, 118) if place == 1 else (112, 137, 214)
        _panel(image, (pill_x, row_y + 7, pill_x + pill_w, row_y + 7 + pill_h), 17,
               top=fill, bottom=fill, outline=border + (170,), width=1)
        draw.text((pill_x + pill_w // 2, row_y + 7 + pill_h // 2),
                  f'+{points} репутации', font=font(17, 'Bold'),
                  fill=(154, 255, 181) if place == 1 else (183, 202, 255), anchor='mm')
        row_y += 54
        if place != rows[-1][0]:
            draw.line((M + 26, row_y - 10, W - M - 26, row_y - 10), fill=(94, 83, 124, 100), width=1)
    return y + height


def render_top_card(*, guild_name, guild_icon, category, period_type, period_label,
                    start, end, zone, rows, viewer, limit, awards, updated,
                    participants=None):
    """Возвращает PNG-байты панели рейтинга.

    rows: [{'user', 'name', 'score', 'score_text', 'avatar'}]
    viewer: {'place', 'name', 'score_text'} или None.
    """
    accent = accent_for(category)
    top = list(rows[:max(0, limit)])
    rest = list(rows[3:max(3, limit)]) if limit > 3 else []
    empty = not top
    participants = len(rows) if participants is None else participants
    award_rows = [(place, points) for place, points in enumerate(awards[:3], 1) if points] if awards else []
    award_height = (86 + len(award_rows) * 54) if award_rows else 0

    if empty:
        panel_y, panel_height = 318, 282
        awards_y = panel_y + panel_height + 24
        footer_y = (awards_y + award_height + 34) if award_rows else (awards_y + 36)
        height = footer_y + 38
    else:
        baseline = 620
        list_y = baseline + 24
        personal_y = list_y + max(0, len(rest)) * 66 + 10
        personal_end = personal_y + 92
        awards_y = personal_end + 24
        footer_y = (awards_y + award_height + 34) if award_rows else (personal_end + 34)
        height = footer_y + 38

    image = _background(height)
    draw = ImageDraw.Draw(image)
    _header(image, draw, guild_name, guild_icon, category, period_type, start, end, zone)

    if empty:
        _panel(image, (M, panel_y, W - M, panel_y + panel_height), 24,
               top=(38, 33, 59), bottom=(29, 25, 46), outline=accent + (95,), width=2)
        circle_x, circle_y, radius = W // 2, 402, 44
        draw.ellipse((circle_x - radius, circle_y - radius,
                      circle_x + radius, circle_y + radius), fill=(48, 40, 73))
        if category == 'voice':
            _mic_icon(draw, circle_x, circle_y, 44, accent)
        else:
            _chat_icon(draw, circle_x, circle_y, 44, accent)
        draw.text((W // 2, 476), 'Пока нет участников', font=font(34, 'ExtraBold'),
                  fill=TEXT, anchor='ma')
        draw.text((W // 2, 526), 'Активность за этот период ещё не зафиксирована.',
                  font=font(20, 'Medium'), fill=MUTED, anchor='ma')
        draw.text((W // 2, 556), 'Станьте первым участником рейтинга.',
                  font=font(20, 'Medium'), fill=accent, anchor='ma')
        if award_rows:
            _awards_block(image, draw, awards_y, period_type, category, awards)
    else:
        center_x = (W - 360) // 2
        if len(top) > 1:
            _podium_card(image, draw, (M, baseline - 250, M + 320, baseline), top[1], 2, accent)
        _podium_card(image, draw, (center_x, baseline - 300, center_x + 360, baseline),
                     top[0], 1, accent)
        if len(top) > 2:
            right_x = W - M - 320
            _podium_card(image, draw, (right_x, baseline - 250, right_x + 320, baseline),
                         top[2], 3, accent)

        list_y = baseline + 24
        for index, entry in enumerate(rest, 4):
            row_box = (M, list_y, W - M, list_y + 56)
            fill_top = (36, 30, 57) if index % 2 == 0 else (33, 28, 53)
            _panel(image, row_box, 14, top=fill_top, bottom=fill_top,
                   outline=(80, 70, 108, 80), width=1)
            avatar = _avatar(entry.get('avatar'), 40, accent, entry.get('name'))
            image.alpha_composite(avatar, (M + 14, list_y + 8))
            draw.text((M + 70, list_y + 28), str(index), font=font(21, 'ExtraBold'),
                      fill=accent, anchor='lm')
            name = _fit(draw, entry.get('name') or 'Участник', font(21, 'Medium'),
                        W - 2 * M - 112 - 260)
            draw.text((M + 112, list_y + 28), name, font=font(21, 'Medium'),
                      fill=TEXT, anchor='lm')
            draw.text((W - M - 20, list_y + 28), entry.get('score_text') or '',
                      font=font(21, 'Bold'), fill=(222, 214, 240), anchor='rm')
            list_y += 66

        personal_y = list_y + 10
        _panel(image, (M, personal_y, W - M, personal_y + 92), 18,
               top=(45, 38, 70), bottom=(36, 31, 57), outline=accent + (110,), width=2)
        draw.rounded_rectangle((M, personal_y + 16, M + 5, personal_y + 76), radius=3, fill=accent)
        draw.text((M + 24, personal_y + 16), 'ВАША ПОЗИЦИЯ', font=font(15, 'ExtraBold'),
                  fill=MUTED)
        if viewer:
            place = viewer.get('place')
            draw.text((M + 24, personal_y + 44), f'#{place}', font=font(36, 'ExtraBold'),
                      fill=accent)
            name = _fit(draw, viewer.get('name') or 'Вы', font(21, 'Bold'), W - 2 * M - 240)
            draw.text((M + 150, personal_y + 30), name, font=font(21, 'Bold'), fill=TEXT)
            draw.text((M + 150, personal_y + 58), viewer.get('score_text') or '',
                      font=font(19, 'Medium'), fill=(202, 190, 228))
        else:
            draw.text((M + 24, personal_y + 44), '—', font=font(36, 'ExtraBold'), fill=DIM)
            draw.text((M + 150, personal_y + 30), 'Вы не входите в рейтинг',
                      font=font(21, 'Bold'), fill=TEXT)
            draw.text((M + 150, personal_y + 58), 'Активность за период не зафиксирована',
                      font=font(19, 'Medium'), fill=(202, 190, 228))

        if award_rows:
            _awards_block(image, draw, awards_y, period_type, category, awards)

    footer = (f'Период: {date_range(period_type, start, end)} • '
              f'Участников: {participants} • Обновлено: {updated:%d.%m.%Y %H:%M}')
    draw.text((M, footer_y), _fit(draw, footer, font(17, 'Medium'), W - 2 * M),
              font=font(17, 'Medium'), fill=DIM)

    output = io.BytesIO()
    image.save(output, 'PNG', optimize=True)
    return output.getvalue()


def placeholder_avatar(name, size=128):
    """Круглая заглушка для примеров и тестов."""
    image = _avatar(None, size, (181, 124, 255), name)
    output = io.BytesIO()
    image.save(output, 'PNG')
    return output.getvalue()
