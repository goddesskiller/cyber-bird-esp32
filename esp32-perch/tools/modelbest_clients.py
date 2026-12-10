#!/usr/bin/env python3
import base64
import json
import math
import os
from pathlib import Path
import re
import struct
import time
import urllib.request
import zlib

from bird_profile import validate_profile
from pcm_stream import StreamingResampler, WavPcmDecoder

CHAT_URL = "https://api.modelbest.cn/v1/chat/completions"
SPEECH_URL = "https://api.modelbest.cn/v1/audio/speech"
NARRATION_MODEL = "MiniCPM5-15B-A2.5B"
VOICE_MODEL = "VoxCPM2"
VOICE_STYLE_PREFIX = "(专业、冷静的塔台管制员语气)"
MAX_REFERENCE_BYTES = 5 * 1024 * 1024
CHAFFINCH_MIGRATION = {
    "origin": {"label": "西西伯利亚", "latitude": 60.0, "longitude": 82.0},
    "destination": {"label": "湖南", "latitude": 28.2, "longitude": 112.98},
    "stopovers": [
        {"label": "新疆天山", "latitude": 43.0, "longitude": 86.0},
        {"label": "内蒙古", "latitude": 43.5, "longitude": 116.0},
        {"label": "河北", "latitude": 38.0, "longitude": 115.0},
    ],
    "towerIndex": 3,
    "migrationWindow": "10–3月",
}
_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _key(api_key):
    value = api_key or os.environ.get("MODELBEST_API_KEY")
    if not value:
        raise RuntimeError("MODELBEST_API_KEY is required")
    return value


def _open_with_retries(open_fn, request):
    opener = open_fn or _DIRECT_OPENER.open
    last_error = None
    for attempt in range(3):
        try:
            return opener(request, timeout=180)
        except (OSError, TimeoutError) as error:
            last_error = error
            if attempt < 2:
                time.sleep(0.1 * (attempt + 1))
    raise RuntimeError(f"ModelBest request failed: {last_error}")


def _post_json(url, body, api_key, open_fn):
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {_key(api_key)}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    return _open_with_retries(open_fn, request)


def _json_object(content):
    if not isinstance(content, str):
        raise ValueError("model content is not text")
    start = content.find("{")
    end = content.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("model returned no JSON object")
    try:
        value, consumed = json.JSONDecoder().raw_decode(content[start:])
    except json.JSONDecodeError as error:
        raise ValueError(f"invalid narration JSON: {error.msg}") from error
    trailing = content[start + consumed:].replace("`", "").strip()
    if trailing and set(trailing) != {"}"}:
        raise ValueError(f"narration response has trailing content: {trailing[:160]!r}")
    if not isinstance(value, dict):
        raise ValueError("narration response is not an object")
    return value


def _present(value):
    return isinstance(value, str) and value.strip() and value.strip() != "暂无资料"


def _narration_template(metadata):
    parts = [
        f"为你介绍{metadata.get('zh')}，学名{metadata.get('scientific')}。",
        f"命名者与年份：{metadata.get('authority')}。",
    ]
    if _present(metadata.get("length")) and _present(metadata.get("mass")):
        parts.append(f"体长{metadata['length']}，体重{metadata['mass']}。")
    if _present(metadata.get("months")):
        parts.append(f"{metadata['months']}。")
    if _present(metadata.get("places")):
        parts.append(f"{metadata['places']}。")
    if _present(metadata.get("recordBasis")):
        parts.append(f"{metadata['recordBasis']}。")
    return "".join(parts)


def _validate_narration(value, metadata):
    unknown = sorted(set(value) - {"narration", "captions"})
    if unknown:
        raise ValueError(f"unexpected narration fields: {unknown}")
    text = value.get("narration")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("narration is required")
    text = text.strip()
    if len(text) > 140:
        raise ValueError("narration exceeds 140 characters")
    expected = _narration_template(metadata)
    captions = value.get("captions")
    if not isinstance(captions, list) or not captions:
        raise ValueError("captions must be a non-empty list")
    if len(captions) > 6:
        raise ValueError("captions exceed 6 entries")
    allowed = {metadata.get(key) for key in (
        "zh", "scientific", "authority", "length", "mass", "months", "places", "recordBasis",
    ) if _present(metadata.get(key))}
    cleaned = []
    for caption in captions:
        if not isinstance(caption, str) or not caption.strip():
            raise ValueError("caption must be non-empty text")
        caption = caption.strip()
        if len(caption) > 18:
            raise ValueError("caption exceeds 18 characters")
        if caption not in allowed or caption not in text:
            raise ValueError("caption contains unverified facts")
        cleaned.append(caption)
    if text != expected:
        raise ValueError("narration contains unverified facts or wording")
    return {"narration": text, "captions": cleaned}


def generate_narration(metadata: dict, *, api_key: str | None = None, open_fn=None) -> dict:
    if not isinstance(metadata, dict):
        raise TypeError("metadata must be a dict")
    allowed = {
        key: metadata[key]
        for key in (
            "zh", "en", "scientific", "authority", "length", "mass", "months",
            "places", "recordCutoff", "recordBasis", "sourceCredit",
        )
        if key in metadata
    }
    expected = _narration_template(metadata)
    allowed_captions = [metadata[key] for key in (
        "zh", "scientific", "authority", "recordBasis", "length", "mass", "months", "places",
    ) if _present(metadata.get(key)) and len(metadata[key]) <= 18][:4]
    body = {
        "model": NARRATION_MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是中文鸟类科普编辑。只能整理用户提供的已校验字段，不得补充或改写事实。"
                    "输出一个 JSON 对象，不要 Markdown：narration 必须逐字等于 requiredNarration，"
                    "captions 最多4项，只能逐字选用 allowedCaptions 中的内容，禁止增加其他字段。"
                ),
            },
            {
                "role": "user",
                "content": json.dumps({
                    "metadata": allowed,
                    "requiredNarration": expected,
                    "allowedCaptions": allowed_captions,
                }, ensure_ascii=False),
            },
        ],
        "stream": False,
        "temperature": 0.1,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    with _post_json(CHAT_URL, body, api_key, open_fn) as response:
        payload = json.load(response)
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise ValueError("invalid chat completion response") from error
    return _validate_narration(_json_object(content), metadata)


def generate_bird_profile(metadata: dict, *, api_key: str | None = None, open_fn=None) -> dict:
    if not isinstance(metadata, dict):
        raise TypeError("metadata must be a dict")
    allowed = {key: metadata[key] for key in ("zh", "en", "scientific", "recordBasis") if key in metadata}
    body = {
        "model": NARRATION_MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是中文鸟类科普编辑。输出一个 JSON 对象，不要 Markdown，不要额外字段。"
                    "slogan 限18字且突出辨识度；bodyText 限60字，体长、体重、翼展优先写范围值；"
                    "status 只能是 CR/EN/VU/NT/LC/DD/NE，无法确定时用 DD 或 NE，不得默认 LC；"
                    "diet、habitat、identification、threats 各限80字，threats 可写暂无可靠资料。"
                    "不得编造精确数字或最新官方评估，保护等级仅作 AI 参考。"
                    "只用简体中文，不要输出拉丁学名、命名者或命名年份。"
                ),
            },
            {"role": "user", "content": json.dumps(allowed, ensure_ascii=False)},
        ],
        "stream": False,
        "temperature": 0.1,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    with _post_json(CHAT_URL, body, api_key, open_fn) as response:
        payload = json.load(response)
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise ValueError("invalid chat completion response") from error
    return validate_profile(_json_object(content),
                            scientific=metadata.get("scientific", ""),
                            authority=metadata.get("authority", ""))


def _validate_reference_months(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 40:
        raise ValueError("invalid months")
    text = value.strip()
    numbers = re.findall(r"\d+", text)
    if "月" not in text or not numbers or any(not 1 <= int(number) <= 12 for number in numbers):
        raise ValueError("invalid months")
    return text


def _validate_reference_places(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("places is required")
    text = value.strip()
    if len(text) > 48 or "记录" in text:
        raise ValueError("invalid places")
    return text


def _validate_reference_points(value):
    if not isinstance(value, list) or not value:
        raise ValueError("mapPoints must be non-empty")
    if len(value) > 24:
        raise ValueError("mapPoints exceed 24")
    points = []
    seen = set()
    for item in value:
        if not isinstance(item, dict) or set(item) - {"latitude", "longitude", "label"}:
            raise ValueError("invalid map point")
        try:
            latitude = item["latitude"]
            longitude = item["longitude"]
            if isinstance(latitude, bool) or isinstance(longitude, bool):
                raise TypeError
            latitude = float(latitude)
            longitude = float(longitude)
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("invalid latitude/longitude") from error
        if not math.isfinite(latitude) or not math.isfinite(longitude):
            raise ValueError("map coordinates must be finite")
        if not -90 <= latitude <= 90:
            raise ValueError("invalid latitude")
        if not -180 <= longitude <= 180:
            raise ValueError("invalid longitude")
        key = (math.floor((longitude + 180.0) * 2), math.floor((latitude + 90.0) * 2))
        if key in seen:
            continue
        seen.add(key)
        point = {"latitude": latitude, "longitude": longitude}
        if "label" in item:
            if not isinstance(item["label"], str) or len(item["label"].strip()) > 24:
                raise ValueError("invalid map point label")
            if item["label"].strip():
                point["label"] = item["label"].strip()
        points.append(point)
    return points


def _validate_location(value, role):
    if not isinstance(value, dict):
        raise ValueError(f"invalid {role}")
    unexpected = set(value) - {"label", "latitude", "longitude"}
    if unexpected:
        if role != "tower" or unexpected != {"towerCity"} or value["towerCity"] != "杭州":
            raise ValueError(f"invalid {role}")
    cleaned = {key: value[key] for key in ("label", "latitude", "longitude") if key in value}
    if not isinstance(cleaned.get("label"), str) or not cleaned["label"].strip() or len(cleaned["label"].strip()) > 6:
        raise ValueError(f"invalid {role} label: concise alias must not exceed 6 characters")
    point = _validate_reference_points([cleaned])[0]
    point["label"] = cleaned["label"].strip()
    return point


def _validate_route(value):
    if not isinstance(value, dict):
        raise ValueError("route must be an object")
    expected = {
        "origin", "destination", "stopovers", "towerIndex", "migrationWindow",
        "distanceText", "seasonalStatus", "movement",
    }
    unknown = sorted(set(value) - expected)
    if unknown:
        raise ValueError(f"unexpected route fields: {unknown}")
    missing = sorted(expected - set(value))
    if missing:
        raise ValueError(f"missing route fields: {missing}")
    movement = value["movement"]
    if movement not in {"migrant", "resident"}:
        raise ValueError("invalid movement")
    window = value["migrationWindow"]
    if movement == "resident" and isinstance(window, str) and window.strip() == "全年":
        window = "全年"
    else:
        window = _validate_reference_months(window)
    stopovers = value["stopovers"]
    if not isinstance(stopovers, list) or len(stopovers) > 4:
        raise ValueError("stopovers exceed 4")
    cleaned_stops = [] if not stopovers else [
        _validate_location(item, "stopover") for item in stopovers
    ]
    tower_index = value["towerIndex"]
    if isinstance(tower_index, bool) or not isinstance(tower_index, int) or not 0 <= tower_index <= len(cleaned_stops):
        raise ValueError("invalid towerIndex")
    distance = value["distanceText"]
    if not isinstance(distance, str) or not distance.strip() or len(distance.strip()) > 32 or "约" not in distance:
        raise ValueError("distanceText must be approximate")
    status = value["seasonalStatus"]
    if not isinstance(status, str) or not status.strip() or len(status.strip()) > 24:
        raise ValueError("invalid seasonalStatus")
    return {
        "origin": _validate_location(value["origin"], "origin"),
        "destination": _validate_location(value["destination"], "destination"),
        "stopovers": cleaned_stops,
        "towerIndex": tower_index,
        "migrationWindow": window,
        "distanceText": distance.strip(),
        "seasonalStatus": status.strip(),
        "movement": movement,
    }


def _validate_tower_narration(value, zh):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("narration is required")
    text = value.strip()
    if not 8 <= len(text) <= 160:
        raise ValueError("narration must contain 8–160 characters")
    if zh not in text:
        raise ValueError(f"narration must include Chinese bird name {zh}")
    if "杭州" not in text:
        raise ValueError("narration must include 杭州")
    if "塔台" not in text:
        raise ValueError("narration must use tower radio style")
    if "联络建立" not in text:
        raise ValueError("narration must confirm 联络建立")
    if "请报告" not in text:
        raise ValueError("narration must request flight status with 请报告")
    command_text = text.replace("典型起降地", "")
    if re.search(r"跑道|起飞|降落|起降|Mayday|mayday|紧急|撤离", command_text):
        raise ValueError("narration contains unsupported flight instruction")
    return text


def _validate_bird_reference(value, metadata):
    if not isinstance(value, dict):
        raise ValueError("bird reference must be an object")
    expected = {"profile", "route", "tower", "narration"}
    unknown = sorted(set(value) - expected)
    if unknown:
        raise ValueError(f"unexpected bird reference fields: {unknown}")
    missing = sorted(expected - set(value))
    if missing:
        raise ValueError(f"missing bird reference fields: {missing}")
    zh = metadata.get("zh")
    if not isinstance(zh, str) or not zh.strip():
        raise ValueError("Chinese bird name is required")
    tower = _validate_location(value["tower"], "tower")
    if "杭州" not in tower["label"]:
        raise ValueError("tower must be 杭州")
    return {
        "profile": validate_profile(value["profile"], scientific=metadata.get("scientific", ""),
                                    authority=metadata.get("authority", "")),
        "route": _validate_route(value["route"]),
        "tower": tower,
        "narration": _validate_tower_narration(value["narration"], zh.strip()),
    }


def generate_bird_reference(metadata: dict, *, api_key: str | None = None, open_fn=None) -> dict:
    if not isinstance(metadata, dict):
        raise TypeError("metadata must be a dict")
    allowed = {key: metadata[key] for key in ("zh", "en", "scientific", "authority") if key in metadata}
    body = {
        "model": NARRATION_MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是中文鸟类资料编辑和航空塔台管制员。根据鸟类知识生成 AI 参考内容，"
                    "所有内容均为 AI 参考、非观测轨迹，不得声称来自真实观测数据库或精确轨迹。"
                    "只输出一个 JSON 对象，不要 Markdown，不要额外字段，不得重复或添加多余大括号："
                    "顶层必须且只能包含 profile/route/tower/narration 四个字段，"
                    "tower 必须位于 route 之外，narration 绝对不得省略或移到其他字段中。"
                    "profile 含 slogan/bodyText/status/diet/habitat/identification/threats；"
                    "slogan 限18字，bodyText 限60字，diet/habitat/identification/threats 各限80字；"
                    "bodyText 只写体长、体重、翼展等身体参考数据，优先范围值，不写习性或描述段落。"
                    "route 必须包含 origin/destination/stopovers/towerIndex/migrationWindow/"
                    "distanceText/seasonalStatus/movement。origin 是典型繁殖地，destination 是典型越冬地；"
                    "stopovers 为0–4个不含杭州的普通经停区域，towerIndex 为0到stopovers数量的整数，"
                    "路线顺序为 origin + stopovers[:towerIndex] + tower + stopovers[towerIndex:] + destination。"
                    "migrationWindow 是典型迁飞时间窗，候鸟必须使用阿拉伯数字和‘月’字，例如‘4–8月’；"
                    "留鸟 movement=resident 时 migrationWindow 可为‘全年’，候鸟 movement=migrant。"
                    "distanceText 是以‘约’开头的粗粒度参考航程，seasonalStatus 根据 currentDate 给出参考状态。"
                    "所有地点均为国家/地区粗粒度代表坐标，含 label/latitude/longitude，不得伪造精确观测点。"
                    "origin/destination/stopovers 的 label 必须是不超过6个字的简洁地名，"
                    "优先保留完整核心区域名，不得机械截断。"
                    "tower 为 towerCity 的联络经停，label 必须包含 towerCity（当前为杭州），粗坐标由你给出。"
                    "narration 为8–160字的中文塔台对航班直接通报，必须逐字包含用户消息中 "
                    "requiredChineseName 字段给出的中文鸟名和 towerCity（杭州）。以‘<鸟名>号，杭州塔台。联络建立。’"
                    "建立角色关系，随后用‘你’说明参考航线、当前参考状态和杭州联络经停，"
                    "必须明确写出‘联络建立’，并以‘请报告当前区域与飞行状态，保持频道畅通。’收尾；"
                    "不得写成科普介绍，不显示实际起飞时刻、ETA或真实航班号。"
                    "肯定句和否定句中都不得出现跑道、起飞、降落、Mayday、紧急或撤离等航空指令词；"
                    "‘典型起降地’仅是地点描述，允许使用，但其他起降说法和指令仍禁止。"
                    "profile.status 为独立必填字段，只能是 CR/EN/VU/NT/LC/DD/NE，"
                    "不得省略；无法确定时用 DD 或 NE，不得默认 LC。"
                    "只使用简体中文，不输出拉丁学名、命名者或命名年份。"
                ),
            },
            {"role": "user", "content": json.dumps({
                "metadata": allowed,
                "requiredChineseName": allowed.get("zh"),
                "requiredProfileFields": [
                    "slogan", "bodyText", "status", "diet", "habitat", "identification", "threats",
                ],
                "currentDate": metadata.get("currentDate", time.strftime("%Y-%m-%d")),
                "towerCity": metadata.get("towerCity", "杭州"),
            }, ensure_ascii=False)},
        ],
        "stream": False,
        "temperature": 0.2,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    for attempt in range(2):
        try:
            with _post_json(CHAT_URL, body, api_key, open_fn) as response:
                payload = json.load(response)
            content = payload["choices"][0]["message"]["content"]
            return _validate_bird_reference(_json_object(content), metadata)
        except (KeyError, IndexError, TypeError) as error:
            if attempt:
                raise ValueError("invalid chat completion response") from error
        except ValueError:
            if attempt:
                raise
    return None


def _validate_approach(value):
    if not isinstance(value, dict):
        raise ValueError("approach must be an object")
    required = {"runway", "altitudeM", "distanceKm", "groundSpeedKt", "windDirection", "windSpeedMps"}
    if set(value) != required:
        raise ValueError("approach fields are incomplete")
    if value["runway"] not in ("01", "02", "03", "04"):
        raise ValueError("invalid balcony runway")
    for key, minimum, maximum in (("altitudeM", 30, 180), ("groundSpeedKt", 18, 32),
                                  ("windSpeedMps", 1, 6)):
        if isinstance(value[key], bool) or not isinstance(value[key], int) or not minimum <= value[key] <= maximum:
            raise ValueError(f"invalid {key}")
    if isinstance(value["distanceKm"], bool) or not isinstance(value["distanceKm"], (int, float)) \
            or not 0.4 <= value["distanceKm"] <= 2.5:
        raise ValueError("invalid distanceKm")
    if value["windDirection"] not in ("东", "南", "西", "北", "东南", "东北", "西南", "西北"):
        raise ValueError("invalid windDirection")
    return value


def _validate_landing_narration(value, zh, approach):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("narration is required")
    text = value.strip()
    if not 8 <= len(text) <= 160:
        raise ValueError("narration must contain 8–160 characters")
    compact = "".join(text.split())
    if zh not in compact or "杭州塔台" not in compact:
        raise ValueError("narration must include the bird callsign and 杭州塔台")
    if f"允许降落阳台{approach['runway']}号跑道" not in compact:
        raise ValueError("narration must clear the exact simulated balcony runway")
    measurements = (
        f"{approach['altitudeM']}米",
        f"{approach['distanceKm']:.1f}公里",
        f"{approach['groundSpeedKt']}节",
        f"{approach['windDirection']}风",
        f"{approach['windSpeedMps']}米每秒",
    )
    if sum(measurement in compact for measurement in measurements) < 3:
        raise ValueError("narration needs at least three simulated approach measurements")
    if "体长" in compact or "体重" in compact:
        raise ValueError("landing narration must not become a science lecture")
    if re.search(r"真实传感器|实测|真实机场|萧山机场|真实航班|Mayday|mayday|紧急|撤离", compact):
        raise ValueError("narration contains unsupported real-world claims")
    return text


def _validate_landing_reference(value, metadata, approach):
    if not isinstance(value, dict):
        raise ValueError("bird reference must be an object")
    expected = {"profile", "route", "tower", "narration"}
    if set(value) != expected:
        raise ValueError("bird reference fields are incomplete or unexpected")
    zh = metadata.get("zh")
    if not isinstance(zh, str) or not zh.strip():
        raise ValueError("Chinese bird name is required")
    tower = _validate_location(value["tower"], "tower")
    if "杭州" not in tower["label"]:
        raise ValueError("tower must be 杭州")
    route = _validate_route(value["route"])
    endpoints = (route["origin"]["label"], route["destination"]["label"])
    generic_labels = {"中国南方", "北方繁殖地", "南方越冬地"}
    if any("杭州" in label or label in generic_labels for label in endpoints):
        raise ValueError("migration endpoints must preserve the full breeding-to-wintering route")
    if zh.strip() == "大杜鹃" and (
            "西伯利亚" not in route["origin"]["label"] or
            "印度" not in route["destination"]["label"] and
            "东南亚" not in route["destination"]["label"]):
        raise ValueError("大杜鹃必须保留西伯利亚至印度及东南亚的完整迁徙路线")
    if zh.strip() == "苍头燕雀":
        for key in ("origin", "destination", "stopovers", "towerIndex", "migrationWindow"):
            if route[key] != CHAFFINCH_MIGRATION[key]:
                raise ValueError("苍头燕雀必须保留中国段：西西伯利亚、新疆天山、内蒙古、河北、杭州、湖南")
    return {
        "profile": validate_profile(value["profile"], scientific=metadata.get("scientific", ""),
                                    authority=metadata.get("authority", "")),
        "route": route,
        "tower": tower,
        "narration": _validate_landing_narration(value["narration"], zh.strip(), approach),
    }


def generate_landing_reference(metadata: dict, approach: dict, *, api_key: str | None = None, open_fn=None) -> dict:
    if not isinstance(metadata, dict):
        raise TypeError("metadata must be a dict")
    approach = _validate_approach(approach)
    allowed = {key: metadata[key] for key in ("zh", "en", "scientific", "authority") if key in metadata}
    instructions = {
        "metadata": allowed,
        "requiredChineseName": allowed.get("zh"),
        "currentDate": metadata.get("currentDate", time.strftime("%Y-%m-%d")),
        "towerCity": "杭州",
        "simulated": True,
        "approach": approach,
    }
    if allowed.get("zh") == "大杜鹃":
        instructions["requiredMigration"] = {
            "origin": {"label": "西伯利亚", "latitude": 60.0, "longitude": 100.0},
            "destination": {"label": "印度及东南亚", "latitude": 22.0, "longitude": 95.0},
            "migrationWindow": "4–8月",
        }
    elif allowed.get("zh") == "苍头燕雀":
        instructions["requiredMigration"] = CHAFFINCH_MIGRATION
    body = {
        "model": NARRATION_MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是中文鸟类资料编辑和航空塔台管制员，把鸟类仿真为准备降落到用户阳台的航班。"
                    "所有进近数据都是仿真进近数据，不得声称真实传感器、实测、真实机场或真实航班。"
                    "只输出一个 JSON 对象，不要 Markdown：顶层必须且只能包含 profile/route/tower/narration。"
                    "profile 含 slogan/bodyText/status/diet/habitat/identification/threats，"
                    "profile 各字段均为字符串，禁止数组或嵌套对象；slogan 不超过18字，"
                    "bodyText 不超过60字，其余 profile 文本各不超过80字；"
                    "status 只能是 CR/EN/VU/NT/LC/DD/NE，无法确定时用 DD 或 NE。"
                    "origin 是典型繁殖地，destination 是典型越冬地，杭州阳台仅为经停引导点；"
                    "必须使用具体地理名称，禁止‘北方繁殖地’‘南方越冬地’等泛称，"
                    "若提供 requiredMigration，requiredMigration 中的起点、终点和月份必须原样采用，"
                    "坐标也必须一致，若含 stopovers/towerIndex 同样必须原样采用；"
                    "大杜鹃必须保留西伯利亚至印度及东南亚；"
                    "苍头燕雀必须保留西西伯利亚至湖南的中国段，依次经停新疆天山、内蒙古、河北后抵达杭州；"
                    "其他鸟种按其实际迁徙区域填写，在中国有迁徙或越冬记录时必须包含合理的中国经停区域，"
                    "不得只给境外路线，没有中国记录时不得虚构；"
                    "distanceText 必须是 origin 到 destination 的完整迁徙参考航程，不含经停阳台的里程，"
                    "不得把杭州写成起点或终点，不得笼统写中国南方或杭州；"
                    "route 必须包含 origin/destination/stopovers/towerIndex/migrationWindow/"
                    "distanceText/seasonalStatus/movement，地点均为 AI 参考的粗粒度区域坐标，"
                    "distanceText 不超过32字且包含‘约’，seasonalStatus 不超过24字，stopovers 最多4个，"
                    "towerIndex 为整数，movement 只能为 migrant 或 resident，"
                    "migrationWindow 为包含1–12数字和‘月’的字符串，例如‘4–8月’（resident 可为‘全年’），"
                    "origin/destination/stopovers 的 label 不超过6个字，路线为 "
                    "origin + stopovers[:towerIndex] + tower + stopovers[towerIndex:] + destination。"
                    "tower 必须且只能包含 label/latitude/longitude，label 为不超过6个字且包含杭州的名称，"
                    "latitude/longitude 为数值，不得使用 city/coordText/coordinates 或附加 approach 字段；"
                    "route 的 origin/destination/stopovers 也只能使用 label/latitude/longitude 且坐标为数值。"
                    "narration 为8–160字的中文塔台通报，必须包含 requiredChineseName 的鸟名呼号和‘杭州塔台’，"
                    "使用 approach 中至少三项高度、距离、地速、风向或风速，数值必须与 approach 一致，"
                    "明确写出‘允许降落阳台<runway>号跑道’，以落地后报告或保持频道畅通收尾。"
                    "不得串联体长、体重、习性等科普，不得出现真实机场、真实航班号、Mayday、紧急或撤离。"
                    "只使用简体中文，不输出拉丁学名、命名者或命名年份。"
                ),
            },
            {"role": "user", "content": json.dumps(instructions, ensure_ascii=False)},
        ],
        "stream": False,
        "temperature": 0.2,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    for attempt in range(2):
        try:
            with _post_json(CHAT_URL, body, api_key, open_fn) as response:
                payload = json.load(response)
            content = payload["choices"][0]["message"]["content"]
            return _validate_landing_reference(_json_object(content), metadata, approach)
        except (KeyError, IndexError, TypeError) as error:
            if attempt:
                raise ValueError("invalid chat completion response") from error
        except ValueError as error:
            if attempt:
                raise
            body["messages"][0]["content"] += (
                f"上一次输出未通过校验：{error}。请逐项修正并只输出符合约束的 JSON 对象。"
            )
            body["temperature"] = 0.1
    return None


def _sse_payloads(response):
    lines = []
    for raw in response:
        line = raw.decode("utf-8", "ignore").strip()
        if not line:
            if lines:
                yield "".join(lines).strip()
                lines = []
            continue
        if line.startswith("data:"):
            lines.append(line[5:].lstrip())
    if lines:
        yield "".join(lines).strip()


def _decode_audio_stream(response):
    audio = bytearray()
    done = False
    for payload in _sse_payloads(response):
        if not payload:
            continue
        if payload == "[DONE]":
            done = True
            break
        try:
            event = json.loads(payload)
        except json.JSONDecodeError as error:
            raise ValueError("invalid speech SSE event") from error
        event_type = event.get("type")
        if event_type == "error" or "error" in event:
            raise RuntimeError("VoxCPM2 returned an error event")
        if event_type == "speech.audio.done":
            done = True
            break
        if event_type != "speech.audio.delta":
            continue
        encoded = event.get("audio")
        if not isinstance(encoded, str):
            raise ValueError("speech audio delta has no audio field")
        if not encoded:
            continue
        try:
            audio.extend(base64.b64decode(encoded, validate=True))
        except (ValueError, TypeError) as error:
            raise ValueError("invalid base64 speech audio") from error
    if not done:
        raise ValueError("speech stream ended before [DONE]")
    if not audio:
        raise ValueError("speech stream contains no audio")
    return bytes(audio)


def _wav_pcm(data):
    if not data.startswith(b"RIFF") or data[8:12] != b"WAVE":
        return data
    offset = 12
    pcm = None
    format_valid = False
    while offset + 8 <= len(data):
        chunk = data[offset:offset + 4]
        size = struct.unpack_from("<I", data, offset + 4)[0]
        content = data[offset + 8:]
        if chunk == b"fmt ":
            if size < 16 or len(content) < 16:
                raise ValueError("invalid WAV format chunk")
            audio_format, channels, sample_rate = struct.unpack_from("<HHI", content, 0)
            bits = struct.unpack_from("<H", content, 14)[0]
            format_valid = audio_format == 1 and channels == 1 and sample_rate == 48000 and bits == 16
            if not format_valid:
                raise ValueError("WAV must be 48 kHz, 16-bit, mono PCM")
        elif chunk == b"data":
            pcm = content if size == 0xFFFFFFFF else content[:size]
            break
        if size == 0xFFFFFFFF:
            break
        offset += 8 + size + (size & 1)
    if pcm is None:
        raise ValueError("WAV has no data chunk")
    return pcm


def synthesize_voxcpm2(text: str, reference: Path, *, reference_text: str | None = None,
                       api_key: str | None = None, open_fn=None) -> bytes:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("speech input is required")
    if reference_text is not None:
        if not isinstance(reference_text, str) or not reference_text.strip():
            raise ValueError("reference_text must be non-empty")
        reference_text = reference_text.strip()
    reference = Path(reference)
    if not reference.is_file():
        raise ValueError("voice reference is missing")
    if reference.stat().st_size > MAX_REFERENCE_BYTES:
        raise ValueError("voice reference exceeds 5 MiB")
    if reference.suffix.lower() != ".wav":
        raise ValueError("voice reference must be WAV")
    reference_b64 = base64.b64encode(reference.read_bytes()).decode("ascii")
    body = {
        "model": VOICE_MODEL,
        "input": VOICE_STYLE_PREFIX + text.strip(),
        "ref_audio": f"data:audio/wav;base64,{reference_b64}",
        "response_format": "wav",
    }
    if reference_text is not None:
        body["ref_text"] = reference_text
    with _post_json(SPEECH_URL, body, api_key, open_fn) as response:
        data = _decode_audio_stream(response)
    pcm = _wav_pcm(data)
    if not pcm:
        raise ValueError("empty PCM response")
    if len(pcm) % 2:
        raise ValueError("16-bit PCM has an odd byte count")
    return pcm


def stream_voxcpm2(text: str, reference: Path, *, on_pcm, reference_text: str | None = None,
                   api_key: str | None = None, open_fn=None) -> dict:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("speech input is required")
    if not callable(on_pcm):
        raise TypeError("on_pcm must be callable")
    if reference_text is not None:
        if not isinstance(reference_text, str) or not reference_text.strip():
            raise ValueError("reference_text must be non-empty")
        reference_text = reference_text.strip()
    reference = Path(reference)
    if not reference.is_file():
        raise ValueError("voice reference is missing")
    if reference.stat().st_size > MAX_REFERENCE_BYTES:
        raise ValueError("voice reference exceeds 5 MiB")
    if reference.suffix.lower() != ".wav":
        raise ValueError("voice reference must be WAV")
    reference_b64 = base64.b64encode(reference.read_bytes()).decode("ascii")
    body = {
        "model": VOICE_MODEL,
        "input": VOICE_STYLE_PREFIX + text.strip(),
        "ref_audio": f"data:audio/wav;base64,{reference_b64}",
        "response_format": "wav",
    }
    if reference_text is not None:
        body["ref_text"] = reference_text
    decoder = WavPcmDecoder()
    resampler = StreamingResampler()
    crc = 0
    size = 0
    done = False

    def emit(pcm):
        nonlocal crc, size
        if not pcm:
            return
        on_pcm(pcm)
        crc = zlib.crc32(pcm, crc) & 0xFFFFFFFF
        size += len(pcm)

    with _post_json(SPEECH_URL, body, api_key, open_fn) as response:
        for payload in _sse_payloads(response):
            if not payload:
                continue
            if payload == "[DONE]":
                done = True
                break
            try:
                event = json.loads(payload)
            except json.JSONDecodeError as error:
                raise ValueError("invalid speech SSE event") from error
            event_type = event.get("type")
            if event_type == "error" or "error" in event:
                raise RuntimeError("VoxCPM2 returned an error event")
            if event_type == "speech.audio.done":
                done = True
                break
            if event_type != "speech.audio.delta":
                continue
            encoded = event.get("audio")
            if not isinstance(encoded, str):
                raise ValueError("speech audio delta has no audio field")
            if not encoded:
                continue
            try:
                decoded = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError) as error:
                raise ValueError("invalid base64 speech audio") from error
            emit(resampler.process(decoder.feed(decoded)))
    if not done:
        raise ValueError("speech stream ended before [DONE]")
    emit(resampler.process(decoder.finish()))
    emit(resampler.finish())
    if not size:
        raise ValueError("speech stream contains no audio")
    return {"bytes": size, "frames": size // 2, "crc": f"{crc:08x}"}
