#!/usr/bin/env python3
from dataclasses import dataclass
import re
import struct

import numpy as np
from PIL import Image, ImageDraw

MAP_HEADER = struct.Struct("<4sHHI")
MAP_POINT = struct.Struct("<HHBBH")
WORLD_WIDTH = 480
WORLD_HEIGHT = 192
WORLD_BYTES = WORLD_WIDTH * WORLD_HEIGHT * 2


@dataclass(frozen=True)
class Hotspot:
    x: float
    y: float
    radius: float


@dataclass(frozen=True)
class RouteNode:
    x: int
    y: int
    radius: int
    role: int


def _validate_route_nodes(nodes):
    nodes = list(nodes)
    if not 3 <= len(nodes) <= 7:
        raise ValueError("invalid route nodeCount")
    for node in nodes:
        if node.role not in {1, 2, 3, 4}:
            raise ValueError("invalid route role")
        if not 0 <= node.x <= 1000 or not 0 <= node.y <= 400:
            raise ValueError("route node is outside 1000x400")
        if not 1 <= int(round(node.radius * 10)) <= 255:
            raise ValueError("route radius is outside uint8")
    if sum(node.role == 3 for node in nodes) != 1:
        raise ValueError("route must contain exactly one tower")
    if nodes[0].role != 1:
        raise ValueError("route must start with origin")
    if nodes[-1].role != 4:
        raise ValueError("route must end with destination")
    if any(node.role not in {2, 3} for node in nodes[1:-1]):
        raise ValueError("middle nodes must be stopovers or tower")
    return nodes


def encode_route(nodes: list[RouteNode]) -> bytes:
    nodes = _validate_route_nodes(nodes)
    encoded = bytearray(MAP_HEADER.pack(b"PRTE", 1, 0, len(nodes)))
    for node in nodes:
        encoded.extend(MAP_POINT.pack(
            int(round(node.x)), int(round(node.y)), int(round(node.radius * 10)), node.role, 0,
        ))
    return bytes(encoded)


def validate_route(data: bytes) -> list[RouteNode]:
    if len(data) < MAP_HEADER.size:
        raise ValueError("route is truncated")
    magic, version, reserved, count = MAP_HEADER.unpack_from(data)
    if magic != b"PRTE":
        raise ValueError("invalid PRTE magic")
    if version != 1 or reserved != 0:
        raise ValueError("invalid PRTE header")
    if len(data) != MAP_HEADER.size + count * MAP_POINT.size:
        raise ValueError("route is truncated")
    nodes = []
    for index in range(count):
        x, y, radius, role, reserved = MAP_POINT.unpack_from(data, MAP_HEADER.size + index * MAP_POINT.size)
        if reserved != 0:
            raise ValueError("invalid route reserved field")
        nodes.append(RouteNode(x, y, radius / 10, role))
    return _validate_route_nodes(nodes)


def _attributes(tag):
    return dict(re.findall(r"([A-Za-z_:][-A-Za-z0-9_:.]*)=\"([^\"]*)\"", tag))


def _view_box(svg):
    match = re.search(r"\bviewBox=\"([^\"]+)\"", svg)
    if not match or match.group(1).split() != ["0", "0", "1000", "400"]:
        raise ValueError("unsupported map viewBox")


def parse_hotspots(html: str) -> list[Hotspot]:
    match = re.search(r'<div\s+class="map"[^>]*>(.*?)</div>', html, re.S)
    if not match:
        raise ValueError("Bird Album map block is missing")
    svg_match = re.search(r"<svg\b[^>]*>(.*?)</svg>", match.group(1), re.S)
    if not svg_match:
        raise ValueError("Bird Album map SVG is missing")
    svg = svg_match.group(0)
    _view_box(svg)
    points = []
    for tag in re.findall(r"<circle\b[^>]*>", svg):
        attributes = _attributes(tag)
        try:
            x = float(attributes["cx"])
            y = float(attributes["cy"])
            radius = float(attributes["r"])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("invalid map circle") from error
        if not all(np.isfinite(value) for value in (x, y, radius)) or radius <= 0:
            raise ValueError("invalid map circle values")
        if not 0 <= x <= 1000 or not 0 <= y <= 400:
            raise ValueError("map circle is outside 1000x400")
        points.append(Hotspot(x, y, radius))
    return points


def encode_hotspots(points: list[Hotspot]) -> bytes:
    if len(points) > 0xFFFFFFFF:
        raise ValueError("too many map points")
    encoded = bytearray(MAP_HEADER.pack(b"PMAP", 1, 0, len(points)))
    for point in points:
        x = int(round(point.x))
        y = int(round(point.y))
        radius = int(round(point.radius * 10))
        if not 0 <= x <= 1000 or not 0 <= y <= 400:
            raise ValueError("hotspot is outside 1000x400")
        if not 1 <= radius <= 255:
            raise ValueError("hotspot radius is outside uint8")
        encoded.extend(MAP_POINT.pack(x, y, radius, 0, 0))
    return bytes(encoded)


def _channel(value):
    contrasted = ((value / 255.0 - 0.5) * 1.4 + 0.5) * 0.72
    return int(round(max(0.0, min(1.0, contrasted)) * 255))


def render_world_dots(svg_text: str) -> bytes:
    _view_box(svg_text)
    image = Image.new("RGB", (WORLD_WIDTH, WORLD_HEIGHT), (7, 17, 27))
    draw = ImageDraw.Draw(image)
    color = tuple(_channel(value) for value in (216, 214, 206))
    for tag in re.findall(r"<circle\b[^>]*>", svg_text):
        attributes = _attributes(tag)
        try:
            cx = float(attributes["cx"])
            cy = float(attributes["cy"])
            radius = float(attributes["r"])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("invalid world circle") from error
        x = cx * (WORLD_WIDTH - 1) / 1000.0
        y = cy * (WORLD_HEIGHT - 1) / 400.0
        r = max(0.55, radius * WORLD_WIDTH / 1000.0)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=color)
    rgb = np.asarray(image, dtype=np.uint16)
    packed = ((rgb[..., 0] >> 3) << 11) | ((rgb[..., 1] >> 2) << 5) | (rgb[..., 2] >> 3)
    return packed.astype("<u2").tobytes()
