import csv
from datetime import datetime
import json
import os
from pathlib import Path
import time


class SessionTiming:
    CSV_FIELDS = [
        "timestamp", "session", "scientificName", "chineseName", "englishName",
        "confidence", "outcome", "birdnet_ms", "birdnet_to_playback_ms", "identity_cache_ms", "minicpm_ms",
        "live_detail_ms", "vox_first_chunk_ms", "playback_after_vox_ms",
        "vox_stream_ms", "recognition_to_playback_ms", "total_session_ms",
        "device_render_ms", "runway",
    ]

    def __init__(self, recognition=None, *, output_dir=None, clock=time.monotonic):
        self.recognition = recognition
        self.output_dir = Path(output_dir or os.environ.get(
            "PERCH_NARRATION_DIR", ".superpowers/birdnet-cache/narrations"))
        self.clock = clock
        self.started = clock()
        self.timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
        self.session = ""
        self.chinese_name = ""
        self.approach = {}
        self.events = {}
        self.metadata = {}
        self.written = False

    def set_recognition(self, recognition):
        self.recognition = recognition

    def set_session(self, session, approach, *, chinese_name=""):
        self.session = session
        self.approach = dict(approach)
        self.chinese_name = chinese_name

    def mark(self, event, **metadata):
        if event not in self.events:
            self.events[event] = round((self.clock() - self.started) * 1000)
        self.metadata.update(metadata)

    def duration(self, start, end):
        if start not in self.events or end not in self.events:
            return None
        return self.events[end] - self.events[start]

    def row(self, outcome):
        recognition = self.recognition
        return {
            "timestamp": self.timestamp,
            "session": self.session,
            "scientificName": getattr(recognition, "scientific_name", ""),
            "chineseName": self.chinese_name,
            "englishName": getattr(recognition, "english_name", ""),
            "confidence": getattr(recognition, "confidence", None),
            "outcome": outcome,
            "birdnet_ms": self.events.get("birdnet"),
            "birdnet_to_playback_ms": self.duration("birdnet", "playback_start"),
            "identity_cache_ms": self.duration("birdnet", "cache"),
            "minicpm_ms": self.duration("prepare_start", "minicpm"),
            "live_detail_ms": self.duration("minicpm", "detail_ack"),
            "vox_first_chunk_ms": self.duration("vox_start", "first_chunk"),
            "playback_after_vox_ms": self.duration("vox_start", "playback_start"),
            "vox_stream_ms": self.duration("vox_start", "stream_complete"),
            "recognition_to_playback_ms": self.events.get("playback_start"),
            "total_session_ms": self.events.get("stream_complete"),
            "device_render_ms": self.metadata.get("render_ms"),
            "runway": self.approach.get("runway", ""),
            "approach": self.approach,
        }

    def finish(self, outcome="playing", *, force=False):
        if self.written:
            return False
        if not force and not {"playback_start", "stream_complete"}.issubset(self.events):
            return False
        row = self.row(outcome)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        with (self.output_dir / "timings.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        csv_path = self.output_dir / "timings.csv"
        with csv_path.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=self.CSV_FIELDS)
            if handle.tell() == 0:
                writer.writeheader()
            writer.writerow({key: row.get(key) for key in self.CSV_FIELDS})
        self.written = True
        print(f"timing saved: session={self.session} outcome={outcome} "
              f"birdnet={row['birdnet_ms']}ms minicpm={row['minicpm_ms']}ms "
              f"firstChunk={row['vox_first_chunk_ms']}ms "
              f"recognitionToPlayback={row['birdnet_to_playback_ms']}ms", flush=True)
        return True
