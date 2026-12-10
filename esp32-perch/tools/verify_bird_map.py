#!/usr/bin/env python3
from pathlib import Path
import struct

from bird_map import RouteNode, encode_hotspots, encode_route, parse_hotspots, render_world_dots, validate_route

ROOT = Path(__file__).resolve().parents[1]
failures = []


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def run(name, check):
    try:
        check()
        print(f"PASS: {name}")
    except Exception as error:
        failures.append(f"{name}: {error}")


def expect_error(action, fragment):
    try:
        action()
    except Exception as error:
        require(fragment in str(error), f"expected {fragment!r} in {error!r}")
        return
    raise AssertionError("expected an exception")


def test_parse_real_map():
    html = (ROOT / "tools/fixtures/grey-rumped-treeswift-map.html").read_text(encoding="utf-8")
    points = parse_hotspots(html)
    require(len(points) == 43, f"expected 43 hotspots, got {len(points)}")
    first = points[0]
    last = points[-1]
    require((first.x, first.y, first.radius) == (781.0, 234.0, 3.4), first)
    require((last.x, last.y, last.radius) == (789.0, 226.0, 10.2), last)
    require(all(point.y != 16.0 for point in points), "page icon circles leaked into hotspots")
    require(all(0 <= point.x <= 1000 and 0 <= point.y <= 400 and point.radius > 0 for point in points),
            "hotspot outside original viewBox")
    binary = encode_hotspots(points)
    require(len(binary) == 12 + 43 * 8, len(binary))
    magic, version, reserved, count = struct.unpack_from("<4sHHI", binary)
    require((magic, version, reserved, count) == (b"PMAP", 1, 0, 43), "bad PMAP header")
    x, y, radius, flags, point_reserved = struct.unpack_from("<HHBBH", binary, 12)
    require((x, y, radius, flags, point_reserved) == (781, 234, 34, 0, 0), "bad first point")
    x, y, radius, flags, point_reserved = struct.unpack_from("<HHBBH", binary, 12 + 42 * 8)
    require((x, y, radius, flags, point_reserved) == (789, 226, 102, 0, 0), "bad last point")


def test_empty_and_invalid_maps():
    require(parse_hotspots('<div class="map"><svg viewBox="0 0 1000 400"></svg></div>') == [],
            "empty map should have no points")
    expect_error(lambda: parse_hotspots("<html>no map</html>"), "map")
    expect_error(lambda: parse_hotspots('<div class="map"><svg viewBox="0 0 10 10"></svg></div>'), "viewBox")
    expect_error(lambda: encode_hotspots([type("Point", (), {"x": 1001, "y": 0, "radius": 1})()]), "1000")


def test_world_render():
    svg = (ROOT / "tools/fixtures/world-dots.svg").read_text(encoding="utf-8")
    require(svg.count("<circle ") == 3871, "real world fixture changed")
    pixels = render_world_dots(svg)
    require(len(pixels) == 480 * 192 * 2, len(pixels))
    require(any(pixels), "world background is blank")
    require(pixels != b"\xff" * len(pixels), "world background is saturated")
    expect_error(lambda: render_world_dots('<svg viewBox="0 0 1 1"></svg>'), "viewBox")


def route_nodes():
    return [
        RouteNode(100, 100, 20, 1),
        RouteNode(200, 120, 20, 2),
        RouteNode(300, 140, 25, 3),
        RouteNode(400, 160, 20, 2),
        RouteNode(500, 180, 25, 4),
    ]


def test_route_format():
    data = encode_route(route_nodes())
    require(len(data) == 12 + 5 * 8, len(data))
    magic, version, reserved, count = struct.unpack_from("<4sHHI", data)
    require((magic, version, reserved, count) == (b"PRTE", 1, 0, 5), "bad PRTE header")
    roles = [struct.unpack_from("<HHBBH", data, 12 + index * 8)[3] for index in range(5)]
    require(roles == [1, 2, 3, 2, 4], roles)
    decoded = validate_route(data)
    require(decoded == route_nodes(), "PRTE round trip changed nodes")
    expect_error(lambda: validate_route(b"PMAP" + data[4:]), "PRTE")
    expect_error(lambda: validate_route(data[:16]), "truncated")
    expect_error(lambda: encode_route(route_nodes()[:2]), "nodeCount")
    expect_error(lambda: encode_route(route_nodes() + [RouteNode(600, 200, 20, 5)]), "role")
    expect_error(lambda: encode_route([RouteNode(100, 100, 20, 2), *route_nodes()[1:]]), "origin")
    expect_error(lambda: encode_route([*route_nodes()[:-1], RouteNode(500, 180, 25, 2)]), "destination")
    expect_error(lambda: encode_route([*route_nodes(), RouteNode(600, 200, 20, 3)]), "tower")
    expect_error(lambda: encode_route([RouteNode(100, 100, 0, 1), *route_nodes()[1:]]), "radius")


def main():
    run("PRTE route encoding, roles and validation", test_route_format)
    run("real map parsing and PMAP encoding", test_parse_real_map)
    run("empty and invalid maps", test_empty_and_invalid_maps)
    run("world dots RGB565 rendering", test_world_render)
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        raise SystemExit(1)
    print("bird map checks passed: 43 hotspots, 3871 world dots, bounded binary format")


if __name__ == "__main__":
    main()
