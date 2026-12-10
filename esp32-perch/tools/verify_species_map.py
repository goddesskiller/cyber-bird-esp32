#!/usr/bin/env python3
import hashlib
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
PATH = ROOT / "assets" / "species-map.json"


def main():
    if not PATH.exists():
        print("FAIL: assets/species-map.json is missing", file=sys.stderr)
        return 1
    data = json.loads(PATH.read_text(encoding="utf-8"))
    entries = data["entries"]
    failures = []
    if data["formatVersion"] != 1:
        failures.append("formatVersion must be 1")
    if len(entries) != 2423 or data["count"] != 2423:
        failures.append(f"expected 2423 entries, found {len(entries)}")
    if not re.fullmatch(r"[0-9a-f]{40}", data["sourceCommit"]):
        failures.append("sourceCommit must be a full Git commit")
    canonical = json.dumps(entries, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":")).encode("utf-8")
    expected_hash = hashlib.sha256(canonical).hexdigest()
    if data["sha256"] != expected_hash or data["mapVersion"] != expected_hash:
        failures.append("mapVersion/sha256 does not match canonical entries")

    names = [entry["scientificName"] for entry in entries]
    indices = [entry["speciesIndex"] for entry in entries]
    if len(set(names)) != len(names):
        failures.append("duplicate scientific names")
    if len(set(indices)) != len(indices):
        failures.append("duplicate species indices")
    if sorted(indices) != list(range(2423)):
        failures.append("indices must cover 0..2422 exactly")
    if any(set(entry) != {"scientificName", "speciesIndex"} for entry in entries):
        failures.append("split/lump or automatic synonym fields are not allowed")
    mapping = {name: index for name, index in zip(names, indices)}
    if mapping.get("zosterops simplex") != 114:
        failures.append(f"Zosterops simplex must map to 114, got {mapping.get('zosterops simplex')}")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        return 1
    print(f"species map checks passed: {len(entries)} entries, mapVersion {expected_hash}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
