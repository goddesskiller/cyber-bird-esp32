#!/usr/bin/env python3
"""Generate the versioned BirdNET scientific-name to SPECIES index map."""
import hashlib
import json
import pathlib
import re
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = ROOT / "include" / "bird_data.h"
DESTINATION = ROOT / "assets" / "species-map.json"


def main():
    text = SOURCE.read_text(encoding="utf-8")
    symbols = re.findall(r'^\s*\{"([^"]+)",\s*\d+,\s*syl_([A-Za-z0-9_]+),', text, re.M)
    if len(symbols) != 2423:
        raise RuntimeError(f"expected 2423 species, found {len(symbols)}")

    entries = []
    seen_names = set()
    for index, (_, symbol) in enumerate(symbols):
        scientific_name = symbol.replace("_", " ").lower()
        if scientific_name in seen_names:
            raise RuntimeError(f"duplicate scientific name: {scientific_name}")
        seen_names.add(scientific_name)
        entries.append({"scientificName": scientific_name, "speciesIndex": index})

    source_commit = subprocess.check_output(
        ["git", "log", "-1", "--format=%H", "--", "include/bird_data.h"],
        cwd=ROOT, text=True,
    ).strip()
    canonical = json.dumps(entries, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()
    document = {
        "formatVersion": 1,
        "sourceCommit": source_commit,
        "count": len(entries),
        "sha256": digest,
        "mapVersion": digest,
        "entries": entries,
    }
    DESTINATION.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote {DESTINATION.relative_to(ROOT)}: {len(entries)} entries, {digest}")


if __name__ == "__main__":
    main()
