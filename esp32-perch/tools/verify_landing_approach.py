#!/usr/bin/env python3
from pathlib import Path
from unittest import mock

from birdnet_bridge import make_landing_approach
from modelbest_clients import _validate_approach

ROOT = Path(__file__).resolve().parents[1]


def main():
    for previous in (None, "01", "02", "03", "04"):
        with mock.patch("birdnet_bridge.secrets.choice", side_effect=lambda values: values[0]):
            approach = make_landing_approach(previous)
        assert approach["runway"] in {"01", "02", "03", "04"}, approach
        assert approach["runway"] != previous, (previous, approach)
        assert 30 <= approach["altitudeM"] <= 180
        assert 0.4 <= approach["distanceKm"] <= 2.5
        assert 18 <= approach["groundSpeedKt"] <= 32
        assert 1 <= approach["windSpeedMps"] <= 6
    approach = make_landing_approach()
    for runway in ("01", "02", "03", "04"):
        approach["runway"] = runway
        assert _validate_approach(approach) is approach, runway
    approach["runway"] = "05"
    try:
        _validate_approach(approach)
    except ValueError as error:
        assert "runway" in str(error), error
    else:
        raise AssertionError("runway 05 must remain invalid")
    source = (ROOT / "tools/birdnet_bridge.py").read_text(encoding="utf-8")
    assert "self._last_runway" in source
    assert "make_landing_approach(self._last_runway)" in source
    assert 'self._last_runway = approach["runway"]' in source
    print("runway 01–04 are supported and consecutive recognitions cannot repeat the previous runway")


if __name__ == "__main__":
    main()
