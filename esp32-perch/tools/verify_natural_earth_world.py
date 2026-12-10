#!/usr/bin/env python3
import json
import struct
import sys

from natural_earth_world import WORLD_BYTES, WORLD_HEIGHT, WORLD_WIDTH, render_land_geojson

failures = []


def require(condition, message):
    if not condition:
        failures.append(message)


def run(name, check):
    try:
        check()
        print(f"PASS: {name}")
    except Exception as error:
        failures.append(f"{name}: {error}")


def document():
    return json.dumps({
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {
                "type": "MultiPolygon",
                "coordinates": [
                    [[[-180, 90], [0, 90], [0, 0], [-180, 0], [-180, 90]]],
                    [[[0, -90], [180, -90], [180, 0], [0, 0], [0, -90]]],
                ],
            },
        }],
    })


def test_geometry_and_size():
    data = render_land_geojson(document())
    require(len(data) == WORLD_BYTES == 184320, "Natural Earth output must be 184320 bytes")
    require(WORLD_WIDTH == 480 and WORLD_HEIGHT == 192, "world dimensions changed")
    pixels = [struct.unpack_from("<H", data, index)[0] for index in range(0, len(data), 2)]
    require(len(set(pixels)) > 1, "land and ocean must use different colors")
    northeast_ocean = pixels[50 * WORLD_WIDTH + 300]
    southwest_ocean = pixels[150 * WORLD_WIDTH + 100]
    require(northeast_ocean == southwest_ocean, "ocean areas must share the background color")
    require(pixels[10 * WORLD_WIDTH + 10] != northeast_ocean,
            "northwest land must differ from ocean")
    require(pixels[180 * WORLD_WIDTH + 470] != northeast_ocean,
            "southeast land must differ from ocean")


def test_invalid_inputs():
    for text in ("{}", "not json", json.dumps({"type": "FeatureCollection", "features": []})):
        try:
            render_land_geojson(text)
        except ValueError:
            continue
        raise AssertionError("invalid Natural Earth input must be rejected")


def main():
    run("Natural Earth geometry and RGB565 size", test_geometry_and_size)
    run("invalid Natural Earth inputs", test_invalid_inputs)
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        sys.exit(1)
    print("Natural Earth world checks passed")


if __name__ == "__main__":
    main()
