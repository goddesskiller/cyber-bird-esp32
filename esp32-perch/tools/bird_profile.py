#!/usr/bin/env python3
import re

FIELDS = ("slogan", "bodyText", "status", "diet", "habitat", "identification", "threats")
STATUSES = {"CR", "EN", "VU", "NT", "LC", "DD", "NE"}
STATUS_NAMES = {
    "CR": "极危", "EN": "濒危", "VU": "易危", "NT": "近危",
    "LC": "无危", "DD": "数据缺乏", "NE": "未评估",
}
REQUIRED_TEXT = ("slogan", "bodyText", "diet", "habitat", "identification")


def validate_profile(value, *, scientific="", authority=""):
    if not isinstance(value, dict):
        raise ValueError("bird profile must be an object")
    unknown = sorted(set(value) - set(FIELDS))
    if unknown:
        raise ValueError(f"unexpected bird profile fields: {unknown}")
    missing = [field for field in REQUIRED_TEXT + ("status",) if field not in value]
    if missing:
        raise ValueError(f"missing bird profile fields: {missing}")
    profile = {}
    for field in FIELDS:
        item = value.get(field)
        if not isinstance(item, str):
            raise ValueError(f"{field} must be text")
        item = item.strip()
        if field == "status":
            for code, label in STATUS_NAMES.items():
                if item in (code, label, f"{code}（{label}）", f"{code}({label})",
                            f"{label}（{code}）", f"{label}({code})"):
                    item = code
                    break
        if field in REQUIRED_TEXT and (not item or item == "暂无资料"):
            raise ValueError(f"{field} is required")
        if field == "threats" and not item:
            item = "暂无可靠资料"
        limit = 18 if field == "slogan" else 60 if field == "bodyText" else 80
        if len(item) > limit:
            raise ValueError(f"{field} exceeds {limit} characters")
        profile[field] = item
    if profile["status"] not in STATUSES:
        raise ValueError("invalid conservation status")
    for field in REQUIRED_TEXT + ("threats",):
        text = profile[field]
        lowered = text.lower()
        if scientific and scientific.lower() in lowered:
            raise ValueError("taxonomy content is not allowed")
        if authority and authority.lower() in lowered:
            raise ValueError("taxonomy content is not allowed")
        if re.search(r"\b[A-Z][a-z]{2,}\s+[a-z][a-z-]{2,}\b", text):
            raise ValueError("taxonomy content is not allowed")
        if re.search(r"(?:17|18|19|20)\d{2}\s*年", text) or re.search(r",\s*(?:17|18|19|20)\d{2}\b", text):
            raise ValueError("taxonomy content is not allowed")
    return profile


def profile_narration(zh, profile):
    if not isinstance(zh, str) or not zh.strip():
        raise ValueError("Chinese bird name is required")
    profile = validate_profile({field: profile[field] for field in FIELDS})
    parts = [zh.strip(), profile["slogan"], profile["diet"], profile["habitat"], profile["identification"]]
    if profile["threats"] != "暂无可靠资料":
        parts.append(profile["threats"])
    narration = "。".join(part.rstrip("。！？!?") for part in parts) + "。"
    if len(narration) > 240:
        raise ValueError("narration exceeds 240 characters")
    return narration


def profile_to_text(profile):
    optional = {}
    base = validate_profile({field: profile[field] for field in FIELDS})
    profile = dict(base, **{key: value for key, value in profile.items() if key not in FIELDS})
    limits = {
        "months": 40, "places": 96, "recordBasis": 96, "narration": 240,
        "origin": 64, "destination": 64, "tower": 32, "migrationWindow": 40,
        "departureDate": 64, "distanceText": 32, "seasonalStatus": 24, "movement": 8,
    }
    for field, limit in limits.items():
        if field in profile:
            value = profile[field]
            if not isinstance(value, str) or len(value) > limit:
                raise ValueError(f"invalid optional profile field {field}")
            optional[field] = value
    if "towerIndex" in profile and (isinstance(profile["towerIndex"], bool) or
                                    not isinstance(profile["towerIndex"], int) or not 0 <= profile["towerIndex"] <= 4):
        raise ValueError("invalid towerIndex")
    lines = []
    for field in FIELDS + (
        "months", "places", "recordBasis", "origin", "destination", "tower", "towerIndex",
        "migrationWindow", "departureDate", "distanceText", "seasonalStatus", "movement", "narration",
    ):
        value = profile.get(field, optional.get(field))
        if value is None:
            continue
        lines.append(f"{field}={str(value).replace(chr(10), ' ').replace(chr(13), ' ')}")
    return "\n".join(lines) + "\n"
