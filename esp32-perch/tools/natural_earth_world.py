#!/usr/bin/env python3
import argparse
import hashlib
import json
from pathlib import Path
import urllib.request
import zlib

import numpy as np
from PIL import Image, ImageDraw

WORLD_WIDTH = 480
WORLD_HEIGHT = 192
WORLD_BYTES = WORLD_WIDTH * WORLD_HEIGHT * 2
SOURCE_URL = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_land.geojson"
LICENSE = "Natural Earth public domain"


def _polygons(geometry):
    kind = geometry.get("type")
    coordinates = geometry.get("coordinates")
    if kind == "Polygon":
        return [coordinates]
    if kind == "MultiPolygon":
        return coordinates
    raise ValueError(f"unsupported Natural Earth geometry: {kind}")


def _project(point):
    longitude, latitude = float(point[0]), float(point[1])
    return (
        (longitude + 180.0) * (WORLD_WIDTH - 1) / 360.0,
        (90.0 - latitude) * (WORLD_HEIGHT - 1) / 180.0,
    )


def render_land_geojson(text):
    try:
        document = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError("invalid Natural Earth GeoJSON") from error
    features = document.get("features")
    if not isinstance(features, list) or not features:
        raise ValueError("Natural Earth features are missing")
    mask = Image.new("L", (WORLD_WIDTH, WORLD_HEIGHT), 0)
    draw = ImageDraw.Draw(mask)
    count = 0
    for feature in features:
        geometry = feature.get("geometry")
        if not isinstance(geometry, dict):
            continue
        for polygon in _polygons(geometry):
            if not polygon or len(polygon[0]) < 4:
                raise ValueError("invalid Natural Earth polygon")
            draw.polygon([_project(point) for point in polygon[0]], fill=255)
            for hole in polygon[1:]:
                if len(hole) >= 4:
                    draw.polygon([_project(point) for point in hole], fill=0)
            count += 1
    if not count:
        raise ValueError("Natural Earth polygons are missing")
    image = Image.new("RGB", (WORLD_WIDTH, WORLD_HEIGHT), (7, 17, 27))
    image.paste((47, 69, 70), (0, 0, WORLD_WIDTH, WORLD_HEIGHT), mask)
    dots = ImageDraw.Draw(image)
    for y in range(1, WORLD_HEIGHT, 3):
        for x in range(1, WORLD_WIDTH, 3):
            if mask.getpixel((x, y)):
                dots.ellipse((x - 0.6, y - 0.6, x + 0.6, y + 0.6), fill=(112, 132, 122))
    rgb = np.asarray(image, dtype=np.uint16)
    packed = ((rgb[..., 0] >> 3) << 11) | ((rgb[..., 1] >> 2) << 5) | (rgb[..., 2] >> 3)
    return packed.astype("<u2").tobytes()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--preview", type=Path)
    args = parser.parse_args()
    if args.source:
        text = args.source.read_text(encoding="utf-8")
        source = str(args.source)
    else:
        request = urllib.request.Request(SOURCE_URL, headers={"User-Agent": "esp32-perch/1"})
        with urllib.request.urlopen(request, timeout=90) as response:
            text = response.read().decode("utf-8")
        source = SOURCE_URL
    data = render_land_geojson(text)
    if len(data) != WORLD_BYTES:
        raise RuntimeError("unexpected Natural Earth output size")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(data)
    if args.preview:
        preview = Image.new("RGB", (WORLD_WIDTH, WORLD_HEIGHT))
        preview.putdata([
            (((value >> 11) & 31) << 3, ((value >> 5) & 63) << 2, (value & 31) << 3)
            for value in np.frombuffer(data, dtype="<u2")
        ])
        args.preview.parent.mkdir(parents=True, exist_ok=True)
        preview.save(args.preview)
    print(json.dumps({
        "source": source,
        "license": LICENSE,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "crc32": f"{zlib.crc32(data) & 0xFFFFFFFF:08x}",
        "output": str(args.output),
        "preview": str(args.preview) if args.preview else None,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
