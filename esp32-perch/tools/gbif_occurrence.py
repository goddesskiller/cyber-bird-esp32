#!/usr/bin/env python3
from collections import Counter
from dataclasses import dataclass
from datetime import date
import json
import math
from urllib.parse import urlencode
from urllib.request import Request

from bird_map import Hotspot

API_ROOT = "https://api.gbif.org/v1"
ACCEPTED_LICENSES = {"CC0_1_0", "CC_BY_4_0", "CC_BY_NC_4_0"}
LICENSE_URLS = {
    "http://creativecommons.org/publicdomain/zero/1.0/legalcode": "CC0_1_0",
    "https://creativecommons.org/publicdomain/zero/1.0/legalcode": "CC0_1_0",
    "http://creativecommons.org/licenses/by/4.0/legalcode": "CC_BY_4_0",
    "https://creativecommons.org/licenses/by/4.0/legalcode": "CC_BY_4_0",
    "http://creativecommons.org/licenses/by-nc/4.0/legalcode": "CC_BY_NC_4_0",
    "https://creativecommons.org/licenses/by-nc/4.0/legalcode": "CC_BY_NC_4_0",
}


def normalize_license(value):
    if value in ACCEPTED_LICENSES:
        return value
    return LICENSE_URLS.get(str(value or "").strip().rstrip("/"))


@dataclass
class GBIFResult:
    taxon_key: int
    records: list[dict]
    record_cutoff: str
    latest_event_date: str
    truncated: bool
    sparse: bool


def _open_json(url, open_fn):
    opener = open_fn or __import__("urllib.request", fromlist=["urlopen"]).urlopen
    request = Request(url, headers={"User-Agent": "esp32-perch/1"})
    with opener(request, timeout=90) as response:
        return json.load(response)


def _normalize(name):
    return " ".join(str(name).replace("_", " ").lower().split())


def _valid_coordinate(value, minimum, maximum):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and minimum <= value <= maximum


def clean_occurrences(payload, today):
    start = today.replace(year=today.year - 5)
    cleaned = []
    for record in payload.get("results", []):
        try:
            observed = date.fromisoformat(str(record.get("eventDate", ""))[:10])
        except ValueError:
            continue
        if not start <= observed <= today:
            continue
        if str(record.get("occurrenceStatus", "")).upper() not in {"PRESENT", "DETECTED"}:
            continue
        if str(record.get("basisOfRecord", "")).upper() != "HUMAN_OBSERVATION":
            continue
        if record.get("hasGeospatialIssue") is True:
            continue
        license_name = normalize_license(record.get("license") or record.get("datasetLicense"))
        if license_name not in ACCEPTED_LICENSES:
            continue
        latitude = record.get("decimalLatitude")
        longitude = record.get("decimalLongitude")
        if not _valid_coordinate(latitude, -90, 90) or not _valid_coordinate(longitude, -180, 180):
            continue
        cleaned.append(dict(record, eventDate=observed.isoformat(),
                            decimalLatitude=float(latitude), decimalLongitude=float(longitude),
                            license=license_name))
    if not cleaned:
        raise ValueError("no valid GBIF occurrences")
    return cleaned


def project_points(records):
    points = []
    seen = set()
    for record in records:
        latitude = record["decimalLatitude"]
        longitude = record["decimalLongitude"]
        key = (math.floor((longitude + 180.0) * 2), math.floor((latitude + 90.0) * 2))
        if key in seen:
            continue
        seen.add(key)
        points.append(Hotspot(
            x=(longitude + 180.0) * 1000.0 / 360.0,
            y=(90.0 - latitude) * 400.0 / 180.0,
            radius=2.0,
        ))
        if len(points) == 512:
            break
    return points


def monthly_counts(records):
    result = [0] * 12
    for record in records:
        result[int(record["eventDate"][5:7]) - 1] += 1
    return result


def country_counts(records):
    counts = Counter(record.get("countryCode") for record in records if record.get("countryCode"))
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))


def load_occurrences(scientific, today, open_fn=None):
    match = _open_json(f"{API_ROOT}/species/match?" + urlencode({"name": scientific}), open_fn)
    accepted_name = match.get("canonicalName") or match.get("scientificName", "")
    if (str(match.get("status", "")).upper() != "ACCEPTED" or
            str(match.get("rank", "")).upper() != "SPECIES" or
            _normalize(accepted_name) != _normalize(scientific)):
        raise ValueError(f"GBIF accepted species does not match {scientific}")
    taxon_key = match.get("usageKey")
    if not isinstance(taxon_key, int) or taxon_key <= 0:
        raise ValueError("GBIF taxonKey is missing")

    start = today.replace(year=today.year - 5)
    records = []
    total_count = 0
    ended = False
    for offset in (0, 300, 600):
        params = {
            "taxon_key": taxon_key,
            "occurrenceStatus": "PRESENT",
            "basisOfRecord": "HUMAN_OBSERVATION",
            "hasCoordinate": "true",
            "has_geospatial_issue": "false",
            "eventDate": f"{start.isoformat()},{today.isoformat()}",
            "limit": 300,
            "offset": offset,
        }
        page = _open_json(f"{API_ROOT}/occurrence/search?" + urlencode(params, safe=",:"), open_fn)
        total_count = int(page.get("count", 0))
        try:
            records.extend(clean_occurrences(page, today))
        except ValueError as error:
            if "no valid GBIF occurrences" not in str(error):
                raise
        ended = bool(page.get("endOfRecords"))
        if ended:
            break
    if not records:
        raise ValueError("no valid GBIF occurrences")
    truncated = total_count > 900 or not ended
    return GBIFResult(
        taxon_key=taxon_key,
        records=records,
        record_cutoff=today.isoformat(),
        latest_event_date=max(record["eventDate"] for record in records),
        truncated=truncated,
        sparse=len(records) < 12,
    )
