#!/usr/bin/env python3
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlparse

from gbif_occurrence import (
    clean_occurrences,
    country_counts,
    load_occurrences,
    monthly_counts,
    project_points,
)

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 4)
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


def fixture():
    return json.loads((ROOT / "tools/fixtures/gbif-cuckoo.json").read_text(encoding="utf-8"))


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.payload


def fake_open(payload, calls):
    def open_fn(request, timeout):
        calls.append(request.full_url)
        parsed = urlparse(request.full_url)
        if parsed.path.endswith("/species/match"):
            return FakeResponse(payload["speciesMatch"])
        query = parse_qs(parsed.query)
        offset = int(query.get("offset", [0])[0])
        for page in payload["pages"]:
            if page["offset"] == offset:
                return FakeResponse(page)
        raise AssertionError(f"unexpected GBIF offset {offset}")
    return open_fn


def test_clean_and_statistics():
    records = clean_occurrences(fixture()["pages"][0], TODAY)
    require(len(records) == 12, f"expected 12 valid records, got {len(records)}")
    require(monthly_counts(records) == [2, 0, 0, 0, 6, 0, 0, 0, 0, 4, 0, 0], monthly_counts(records))
    require(country_counts(records) == [("CN", 6), ("GB", 4), ("ES", 2)], country_counts(records))
    points = project_points(records)
    require(len(points) == 11, f"only duplicate map grids may be removed: {len(points)}")
    require(sum(monthly_counts(records)) == 12, "map dedupe must not alter statistics")


def test_invalid_records_are_rejected():
    page = deepcopy(fixture()["pages"][0])
    valid = page["results"][0]
    page["results"].extend([
        dict(valid, decimalLatitude=91),
        dict(valid, decimalLongitude=181),
        dict(valid, license="CC_BY_NC_ND_4_0"),
        dict(valid, eventDate="2020-01-01"),
        dict(valid, hasGeospatialIssue=True),
        dict(valid, occurrenceStatus="ABSENT"),
    ])
    records = clean_occurrences(page, TODAY)
    require(len(records) == 12, f"invalid occurrence fields leaked into cleaned set: {len(records)}")
    empty = dict(page, results=[dict(valid, decimalLatitude=None)])
    try:
        clean_occurrences(empty, TODAY)
    except ValueError as error:
        require("no valid" in str(error), f"unexpected empty-data error: {error}")
    else:
        failures.append("N=0 must fail instead of fabricating a package")


def test_load_contract_and_sparse_rules():
    calls = []
    result = load_occurrences("Cuculus canorus", TODAY, open_fn=fake_open(fixture(), calls))
    require(result.taxon_key == 123456, result.taxon_key)
    require(result.record_cutoff == TODAY.isoformat(), result.record_cutoff)
    require(result.latest_event_date == "2024-10-20", result.latest_event_date)
    require(not result.sparse and not result.truncated, (result.sparse, result.truncated))
    require(len(result.records) == 12, len(result.records))
    require(any("eventDate=2021-12-04%2C2026-12-04" in call or "eventDate=2021-12-04,2026-12-04" in call for call in calls), calls)
    for count, expected_sparse in ((1, True), (11, True), (12, False)):
        payload = fixture()
        payload["pages"][0] = dict(payload["pages"][0], count=count,
                                   results=payload["pages"][0]["results"][:count])
        result = load_occurrences("Cuculus canorus", TODAY, open_fn=fake_open(payload, []))
        require(result.sparse == expected_sparse, f"N={count} sparse={result.sparse}")


def test_pagination_cap_and_projection_cap():
    payload = fixture()
    template = payload["pages"][0]["results"][0]
    payload["pages"] = []
    for index, size in enumerate((300, 300, 300)):
        payload["pages"].append({
            "offset": index * 300,
            "limit": 300,
            "count": 901,
            "endOfRecords": False,
            "results": [dict(template) for _ in range(size)],
        })
    result = load_occurrences("Cuculus canorus", TODAY, open_fn=fake_open(payload, []))
    require(len(result.records) == 900, len(result.records))
    require(result.truncated, "count=901 must be marked truncated")
    points = project_points(result.records + [dict(template, decimalLatitude=index * 0.51,
                                                   decimalLongitude=index * 0.51)
                                               for index in range(600)])
    require(len(points) <= 512, f"map cap exceeded: {len(points)}")


def test_live_vocabulary_and_empty_pages():
    template = deepcopy(fixture()["pages"][0]["results"][0])
    for license_url in (
        "http://creativecommons.org/licenses/by/4.0/legalcode",
        "http://creativecommons.org/licenses/by-nc/4.0/legalcode",
        "http://creativecommons.org/publicdomain/zero/1.0/legalcode",
    ):
        live = dict(template, occurrenceStatus="DETECTED", hasGeospatialIssue=None,
                    license=license_url)
        records = clean_occurrences({"results": [live]}, TODAY)
        require(len(records) == 1, f"live GBIF vocabulary rejected: {license_url}")
        require(records[0]["license"] in {"CC0_1_0", "CC_BY_4_0", "CC_BY_NC_4_0"},
                "license URL must normalize to the manifest enum")
    payload = fixture()
    payload["pages"] = [
        {"offset": 0, "limit": 300, "count": 734294, "endOfRecords": False, "results": []},
        dict(payload["pages"][0], offset=300, endOfRecords=True),
    ]
    result = load_occurrences("Cuculus canorus", TODAY, open_fn=fake_open(payload, []))
    require(len(result.records) == 12, "an empty first page must not discard later valid records")


def main():
    run("clean records and exact monthly/country statistics", test_clean_and_statistics)
    run("invalid occurrence rejection", test_invalid_records_are_rejected)
    run("GBIF load contract and sparse thresholds", test_load_contract_and_sparse_rules)
    run("pagination and projection caps", test_pagination_cap_and_projection_cap)
    run("live GBIF vocabulary and empty pages", test_live_vocabulary_and_empty_pages)
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        sys.exit(1)
    print("GBIF occurrence checks passed")


if __name__ == "__main__":
    main()
