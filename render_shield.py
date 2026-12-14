"""Offline renderer for assets/shield.bbmodel -> assets/shield_frames.png.

The Support shield is a dense Blockbench mesh (≈18k triangles). Rendering it on
every card frame in production would be far too slow, so the frames are baked
once with this script and the bot only slices the sprite sheet at runtime.
"""
from __future__ import annotations

import base64
import io
import json
import math
import os
import sys

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.join(HERE, "assets", "shield.bbmodel")
OUTPUT = os.path.join(HERE, "assets", "shield_frames.png")
FRAMES = 24
SIZE = 72
SUPERSAMPLE = 4
YAW_BASE = 8.0
YAW_AMPLITUDE = 10.0
PITCH = -3.0
LIGHT = (-0.35, 0.55, 0.76)


def load_model(path):
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    textures = []
    for item in data.get("textures", []):
        source = item.get("source", "")
        if not source.startswith("data:"):
            textures.append(None)
            continue
        raw = base64.b64decode(source.split(",", 1)[1])
        textures.append(Image.open(io.BytesIO(raw)).convert("RGBA"))
    resolution = data.get("resolution", {"width": 16, "height": 16})
    width = float(resolution.get("width") or 16)
    height = float(resolution.get("height") or 16)
    elements = []
    for element in data.get("elements", []):
        if element.get("export") is False:
            continue
        vertices = element.get("vertices") or {}
        faces = []
        for face in element.get("faces", {}).values():
            keys = face.get("vertices") or []
            if len(keys) < 3 or any(key not in vertices for key in keys):
                continue
            points = [vertices[key] for key in keys[:3]]
            uv = face.get("uv") or {}
            uv_points = [uv.get(key) for key in keys[:3]]
            faces.append((points, uv_points, int(face.get("texture", 0))))
        if faces:
            elements.append(faces)
    return textures, width, height, elements


def rotate(point, yaw, pitch):
    x, y, z = point
    rad = math.radians(yaw)
    cos, sin = math.cos(rad), math.sin(rad)
    x, z = x * cos - z * sin, x * sin + z * cos
    rad = math.radians(pitch)
    cos, sin = math.cos(rad), math.sin(rad)
    y, z = y * cos - z * sin, y * sin + z * cos
    return x, y, z


def normal(a, b, c):
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    length = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
    return nx / length, ny / length, nz / length


def sample(textures, index, uv, width, height):
    if index < 0 or index >= len(textures) or textures[index] is None or uv is None:
        return (210, 210, 215, 255)
    u = sum(point[0] for point in uv) / len(uv)
    v = sum(point[1] for point in uv) / len(uv)
    texture = textures[index]
    x = max(0, min(texture.width - 1, int(u / width * texture.width)))
    y = max(0, min(texture.height - 1, int(v / height * texture.height)))
    return texture.getpixel((x, y))


def transform(elements, angle):
    """Fixed scale/center so the shield never changes size while it sways."""
    points = []
    for element in elements:
        for face, _, _ in element:
            for point in face:
                points.append(rotate(point, angle, PITCH))
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    scale = SIZE * SUPERSAMPLE * 0.92 / max(max_x - min_x, max_y - min_y, 0.001)
    return scale, (min_x + max_x) / 2, (min_y + max_y) / 2


def frame(textures, resolution, elements, angle, fixed=None):
    width, height = resolution
    scale, center_x, center_y = fixed or transform(elements, angle)
    canvas = Image.new("RGBA", (SIZE * SUPERSAMPLE, SIZE * SUPERSAMPLE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    lx, ly, lz = LIGHT
    light_length = math.sqrt(lx * lx + ly * ly + lz * lz)
    lx, ly, lz = lx / light_length, ly / light_length, lz / light_length
    faces = []
    for element in elements:
        for points, uv_points, texture_index in element:
            projected = [rotate(point, angle, PITCH) for point in points]
            nx, ny, nz = normal(*projected)
            if nz <= 0.001:
                continue
            color = sample(textures, texture_index, uv_points, width, height)
            if color[3] < 16:
                continue
            diffuse = max(0.0, nx * lx + ny * ly + nz * lz)
            light = 0.55 + 0.60 * diffuse
            shaded = tuple(min(255, int(channel * light)) for channel in color[:3]) + (color[3],)
            depth = sum(point[2] for point in projected) / 3
            faces.append((depth, projected, shaded))
    if not faces:
        return canvas
    half = SIZE * SUPERSAMPLE / 2
    faces.sort(key=lambda item: item[0])
    for _, projected, color in faces:
        draw.polygon([((point[0] - center_x) * scale + half,
                       -(point[1] - center_y) * scale + half)
                      for point in projected], fill=color)
    return canvas


def main(count=FRAMES):
    textures, width, height, elements = load_model(MODEL)
    print(f"model: {len(elements)} elements, {sum(len(f) for f in elements)} faces", flush=True)
    fixed = transform(elements, YAW_BASE)
    frames = []
    for index in range(count):
        angle = YAW_BASE + YAW_AMPLITUDE * math.sin(index / count * math.tau)
        canvas = frame(textures, (width, height), elements, angle, fixed)
        frames.append(canvas.resize((SIZE, SIZE), Image.Resampling.LANCZOS))
        print(f"frame {index + 1}/{count}", flush=True)
    sheet = Image.new("RGBA", (SIZE * count, SIZE), (0, 0, 0, 0))
    for index, item in enumerate(frames):
        sheet.alpha_composite(item, (SIZE * index, 0))
    sheet.save(OUTPUT)
    print("saved", OUTPUT, sheet.size)
    # A single preview makes visual regressions easy to spot.
    preview = Image.new("RGBA", (SIZE * 3, SIZE), (40, 22, 68, 255))
    for slot, index in enumerate((0, count // 2, count - 1)):
        preview.alpha_composite(frames[index], (SIZE * slot, 0))
    preview.convert("RGB").save(os.path.join(HERE, "examples", "_shield_preview.png"))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else FRAMES)
