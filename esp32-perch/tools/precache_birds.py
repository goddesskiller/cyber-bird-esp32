#!/usr/bin/env python3
"""Prepare resumable Mac-side bird photo and identity caches without model calls."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import zlib

from birdnet_bridge import (
    CACHE_ROOT,
    SPECIES_URL,
    STICKERS_URL,
    _json_resource,
    _safe_name,
    make_cache,
    normalize_scientific,
    validate_complete_metadata,
)


def valid_cache(directory: Path, expected_zh=None) -> bool:
    directory = Path(directory)
    try:
        pixels = (directory / "sticker.rgb565").read_bytes()
        values = {}
        for line in (directory / "meta.txt").read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition("=")
            if separator:
                values[key] = value
        values["speciesIndex"] = int(values["speciesIndex"])
        validate_complete_metadata(values, pixels)
        if expected_zh and values["zh"] != expected_zh:
            return False
        return values["stickerCrc"].lower() == f"{zlib.crc32(pixels) & 0xFFFFFFFF:08x}"
    except (OSError, ValueError, TypeError, KeyError):
        return False


def precache_species(names, *, workers=4, output_root=None, make_cache_fn=make_cache,
                     chinese_names=None, source_root=None):
    if not 1 <= workers <= 8:
        raise ValueError("workers must be between 1 and 8")
    names = list(names)
    root = Path(output_root) if output_root is not None else CACHE_ROOT / "birds"
    report = {"total": len(names), "ready": 0, "reused": 0, "prepared": 0, "failed": []}

    def prepare(name):
        directory = root / _safe_name(name)
        expected_zh = chinese_names.get(name) if chinese_names else None
        if valid_cache(directory, expected_zh=expected_zh):
            return "reused", name, ""
        try:
            if source_root is None:
                make_cache_fn(name, output_root=root)
            else:
                make_cache_fn(name, output_root=root, source_root=source_root)
            if not valid_cache(directory, expected_zh=expected_zh):
                raise ValueError("generated cache failed validation")
            return "prepared", name, ""
        except Exception as error:
            return "failed", name, str(error)

    with ThreadPoolExecutor(max_workers=workers) as executor:
        for index, (status, name, error) in enumerate(executor.map(prepare, names), start=1):
            if status == "failed":
                report["failed"].append({"scientificName": name, "error": error})
            else:
                report["ready"] += 1
                report[status] += 1
            if index % 25 == 0 or index == len(names):
                print(f"precache progress: {index}/{len(names)} ready={report['ready']} "
                      f"reused={report['reused']} prepared={report['prepared']} "
                      f"failed={len(report['failed'])}", flush=True)
    return report


def resource_catalog(source_root=None):
    if source_root is None:
        species_rows = _json_resource(SPECIES_URL, "species.json")["species"]
        sticker_rows = _json_resource(STICKERS_URL, "stickers.json")["stickers"]
    else:
        source_root = Path(source_root)
        species_rows = json.loads((source_root / "data" / "species.json").read_text(encoding="utf-8"))["species"]
        sticker_rows = json.loads((source_root / "data" / "stickers.json").read_text(encoding="utf-8"))["stickers"]
    by_name = {normalize_scientific(row["scientificName"]): row for row in species_rows}
    catalog = []
    for sticker in sticker_rows:
        species = by_name.get(normalize_scientific(sticker["scientificName"]))
        if species and sticker.get("file"):
            catalog.append((sticker["scientificName"],
                            species.get("names", {}).get("zh-Hans", "")))
    return catalog


def resource_species_names():
    return [name for name, _zh in resource_catalog()]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--report", type=Path, default=CACHE_ROOT / "precache-report.json")
    parser.add_argument("--source", type=Path, help="local huashu-bird-sticker repository")
    args = parser.parse_args(argv)
    if not 1 <= args.workers <= 8:
        raise ValueError("workers must be between 1 and 8")
    if args.limit is not None and args.limit < 0:
        raise ValueError("limit must not be negative")
    catalog = resource_catalog(args.source)
    names = [name for name, _zh in catalog]
    if args.limit is not None:
        names = names[:args.limit]
    report = precache_species(names, workers=args.workers,
                              chinese_names=dict(catalog), source_root=args.source)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for failure in report["failed"]:
        print(f"FAILED {failure['scientificName']}: {failure['error']}", flush=True)
    completed = report["ready"] + len(report["failed"])
    print(f"precache: {completed}/{report['total']} ready={report['ready']} "
          f"reused={report['reused']} prepared={report['prepared']} "
          f"failed={len(report['failed'])}", flush=True)
    print(f"report: {args.report}", flush=True)
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
