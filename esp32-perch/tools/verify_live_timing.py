#!/usr/bin/env python3
import csv
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace

from live_timing import SessionTiming


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        recognition = SimpleNamespace(
            scientific_name="Cuculus canorus", english_name="Common Cuckoo", confidence=0.99)
        clock = iter([0, 1.025, 1.1, 4.0, 4.2, 4.2, 5.4, 6.4, 7.0, 7.0])
        trace = SessionTiming(recognition, output_dir=root, clock=lambda: next(clock))
        trace.set_session("cd740b39931656ee", {
            "runway": "02", "altitudeM": 80, "distanceKm": 1.2,
            "groundSpeedKt": 24, "windDirection": "东南", "windSpeedMps": 3,
        }, chinese_name="大杜鹃")
        trace.mark("birdnet")
        trace.mark("prepare_start")
        trace.mark("minicpm")
        trace.mark("detail_ack")
        trace.mark("vox_start")
        trace.mark("first_chunk")
        trace.mark("detail_render", render_ms=1040)
        trace.mark("playback_start")
        trace.mark("stream_complete")
        assert trace.finish("playing") is True
        assert trace.finish("playing") is False

        rows = [json.loads(line) for line in (root / "timings.jsonl").read_text(encoding="utf-8").splitlines()]
        assert len(rows) == 1, rows
        row = rows[0]
        expected = {
            "session": "cd740b39931656ee", "scientificName": "Cuculus canorus",
            "chineseName": "大杜鹃", "outcome": "playing",
            "birdnet_ms": 1025, "birdnet_to_playback_ms": 5975, "minicpm_ms": 2900, "live_detail_ms": 200,
            "vox_first_chunk_ms": 1200, "playback_after_vox_ms": 2800,
            "vox_stream_ms": 2800, "recognition_to_playback_ms": 7000,
            "total_session_ms": 7000, "device_render_ms": 1040,
        }
        for key, value in expected.items():
            assert row[key] == value, (key, row.get(key), value)
        assert row["approach"]["runway"] == "02"
        with (root / "timings.csv").open(encoding="utf-8", newline="") as handle:
            csv_rows = list(csv.DictReader(handle))
        assert len(csv_rows) == 1
        assert csv_rows[0]["recognition_to_playback_ms"] == "7000"
        assert csv_rows[0]["runway"] == "02"

        failure_clock = iter([0, 0.8])
        failure = SessionTiming(recognition, output_dir=root, clock=lambda: next(failure_clock))
        failure.set_recognition(recognition)
        failure.mark("birdnet")
        assert failure.finish("low_confidence", force=True) is True
        rows = [json.loads(line) for line in (root / "timings.jsonl").read_text(encoding="utf-8").splitlines()]
        assert len(rows) == 2
        assert rows[-1]["outcome"] == "low_confidence"
        assert rows[-1]["birdnet_ms"] == 800
        assert rows[-1]["recognition_to_playback_ms"] is None

        bridge = (Path(__file__).resolve().parents[1] / "tools/birdnet_bridge.py").read_text(encoding="utf-8")
        for token in ("SessionTiming", "_begin_timing", "mark(\"playback_start\")",
                      "mark(\"stream_complete\")", "mark(\"first_chunk\")"):
            assert token in bridge, f"live timing hook missing: {token}"
        print("session timing JSONL/CSV, stage durations, failure records and no-duplicate writes passed")


if __name__ == "__main__":
    main()
