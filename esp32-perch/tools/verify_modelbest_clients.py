#!/usr/bin/env python3
import base64
import copy
import io
import json
import os
from pathlib import Path
import tempfile
import wave

from modelbest_clients import (
    _json_object,
    generate_bird_profile,
    generate_bird_reference,
    generate_landing_reference,
    generate_narration,
    synthesize_voxcpm2,
)

FAILURES = []
KEY = "unit-test-secret"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def run(name, check):
    try:
        check()
        print(f"PASS: {name}")
    except Exception as error:
        FAILURES.append(f"{name}: {error}")


def expect_error(action, text=None):
    try:
        action()
    except Exception as error:
        message = str(error)
        if text is not None:
            require(text in message, f"expected {text!r} in {message!r}")
        require(KEY not in message, "API key leaked in exception")
        return message
    raise AssertionError("expected an exception")


class FakeJSONResponse:
    def __init__(self, payload):
        self.payload = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.payload


class FakeSSEResponse:
    def __init__(self, lines):
        self.lines = lines

    def __enter__(self):
        return iter(self.lines)

    def __exit__(self, *args):
        return False


def metadata():
    return {
        "zh": "大杜鹃",
        "scientific": "Cuculus canorus",
        "authority": "Linnaeus, 1758",
        "length": "约32厘米",
        "mass": "约110克",
        "places": "中国记录较多",
        "recordBasis": "记录多不代表鸟更多",
    }


EXPECTED_NARRATION = ("为你介绍大杜鹃，学名Cuculus canorus。命名者与年份：Linnaeus, 1758。"
                      "体长约32厘米，体重约110克。中国记录较多。记录多不代表鸟更多。")
EXPECTED_CAPTIONS = ["大杜鹃", "Linnaeus, 1758", "记录多不代表鸟更多"]


def narration_payload():
    content = json.dumps({"narration": EXPECTED_NARRATION, "captions": EXPECTED_CAPTIONS},
                         ensure_ascii=False)
    return {"choices": [{"message": {"content": f"```json\n{content}\n```"}}]}


def test_narration_contract():
    requests = []

    def fake_open(request, timeout):
        requests.append((request, timeout))
        return FakeJSONResponse(narration_payload())

    result = generate_narration(metadata(), api_key=KEY, open_fn=fake_open)
    require(result == {"narration": EXPECTED_NARRATION, "captions": EXPECTED_CAPTIONS}, result)
    request, timeout = requests[0]
    body = json.loads(request.data)
    require(request.full_url == "https://api.modelbest.cn/v1/chat/completions", request.full_url)
    require(timeout == 180, timeout)
    require(body["model"] == "MiniCPM5-15B-A2.5B", body)
    require(body["stream"] is False and body["temperature"] == 0.1, body)
    require(body["chat_template_kwargs"]["enable_thinking"] is False, body)
    require(body["messages"][-1]["content"].find("大杜鹃") >= 0, "metadata missing from prompt")
    instructions = json.loads(body["messages"][-1]["content"])
    require(instructions["requiredNarration"] == EXPECTED_NARRATION, "prompt lacks the exact safe template")
    require(len(instructions["allowedCaptions"]) <= 4, "prompt must offer at most four caption fields")
    require("最多4项" in body["messages"][0]["content"], "prompt must cap caption count explicitly")
    require(KEY.encode() not in request.data, "key leaked in request body")
    require(request.headers["Authorization"] == f"Bearer {KEY}", "missing auth")


def test_narration_validation():
    cases = [
        ({}, "narration"),
        ({"narration": "x" * 141, "captions": ["ok"]}, "140"),
        ({"narration": "ok", "captions": [str(i) for i in range(7)]}, "6"),
        ({"narration": "ok", "captions": ["字" * 19]}, "18"),
        ({"narration": "ok", "captions": "not-a-list"}, "captions"),
    ]
    for content, fragment in cases:
        def fake_open(request, timeout, content=content):
            return FakeJSONResponse({"choices": [{"message": {"content": json.dumps(content)}}]})
        expect_error(lambda: generate_narration(metadata(), api_key=KEY, open_fn=fake_open), fragment)


def test_narration_rejects_unverified_facts():
    content = json.dumps({"narration": "大杜鹃常把卵产在别的鸟巢里。",
                          "captions": ["认识大杜鹃", "巢寄生习性"]}, ensure_ascii=False)

    def fake_open(request, timeout):
        return FakeJSONResponse({"choices": [{"message": {"content": content}}]})

    expect_error(lambda: generate_narration(metadata(), api_key=KEY, open_fn=fake_open),
                 "unverified")


def wav_bytes(frames):
    output = io.BytesIO()
    with wave.open(output, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(48000)
        handle.writeframes(frames)
    return output.getvalue()


def test_vox_wav_fragmentation():
    pcm = b"\x01\x00\xff\x7f\x00\x80\x00\x00" * 64
    container = wav_bytes(pcm)
    fragments = [container[:3], container[3:17], container[17:53], container[53:91], container[91:]]
    events = []
    for index, fragment in enumerate(fragments):
        encoded = base64.b64encode(fragment).decode()
        cut1 = 3 + index % 4
        cut2 = max(cut1, len(encoded) - 2)
        # Split both the JSON event and its base64 audio across SSE data lines.
        events.extend([
            f'data: {{"type":"speech.audio.delta","request_id":"r{index}",'.encode(),
            f'data: "audio":"{encoded[:cut1]}'.encode(),
            f'data: {encoded[cut1:cut2]}'.encode(),
            f'data: {encoded[cut2:]}"}}'.encode(),
            b"",
        ])
    events.extend([b"data: [DONE]", b""])
    with tempfile.TemporaryDirectory() as directory:
        reference = Path(directory) / "ref.wav"
        reference.write_bytes(wav_bytes(b"\x00\x00" * 240))
        result = synthesize_voxcpm2("测试", reference, api_key=KEY,
                                    open_fn=lambda request, timeout: FakeSSEResponse(events))
    require(result == pcm, f"PCM mismatch: {len(result)} vs {len(pcm)}")


def test_vox_bare_pcm_and_request():
    pcm = b"\x11\x22\x33\x44" * 100
    encoded = base64.b64encode(pcm).decode()
    events = [f'data: {{"type":"speech.audio.delta","audio":"{encoded}"}}'.encode(), b"", b"data: [DONE]", b""]
    requests = []
    with tempfile.TemporaryDirectory() as directory:
        reference = Path(directory) / "ref.wav"
        reference.write_bytes(wav_bytes(b"\x00\x00" * 240))

        def fake_open(request, timeout):
            requests.append((request, timeout))
            return FakeSSEResponse(events)

        result = synthesize_voxcpm2("口播", reference, reference_text="完整逐字稿",
                                    api_key=KEY, open_fn=fake_open)
    require(result == pcm, "bare PCM was not preserved")
    request, timeout = requests[0]
    body = json.loads(request.data)
    require(request.full_url == "https://api.modelbest.cn/v1/audio/speech", request.full_url)
    require(timeout == 180, timeout)
    require(body["model"] == "VoxCPM2", body)
    require(body["input"] == "(专业、冷静的塔台管制员语气)口播", body)
    require(body["ref_text"] == "完整逐字稿", body)
    require(body["response_format"] == "wav", body)
    require(body["ref_audio"].startswith("data:audio/wav;base64,"), body)
    require(KEY.encode() not in request.data, "key leaked in request body")


def test_vox_without_ref_text():
    pcm = b"\x11\x22" * 100
    encoded = base64.b64encode(pcm).decode()
    events = [f'data: {{"type":"speech.audio.delta","audio":"{encoded}"}}'.encode(), b"", b"data: [DONE]", b""]
    requests = []
    with tempfile.TemporaryDirectory() as directory:
        reference = Path(directory) / "ref.wav"
        reference.write_bytes(wav_bytes(b"\x00\x00" * 240))

        def fake_open(request, timeout):
            requests.append(request)
            return FakeSSEResponse(events)

        result = synthesize_voxcpm2("普通克隆", reference, api_key=KEY, open_fn=fake_open)
    require(result == pcm, "ordinary cloning PCM changed")
    body = json.loads(requests[0].data)
    require("ref_text" not in body, body)
    require(body["input"] == "(专业、冷静的塔台管制员语气)普通克隆", body)


def test_vox_audio_done_event():
    pcm = b"\x11\x22\x33\x44" * 100
    encoded = base64.b64encode(pcm).decode()
    events = [
        f'data: {{"type":"speech.audio.delta","audio":"{encoded}"}}'.encode(),
        b"",
        b'data: {"type":"speech.audio.done","usage":{"input_tokens":66,"output_tokens":75,"total_tokens":141}}',
        b"",
    ]
    with tempfile.TemporaryDirectory() as directory:
        reference = Path(directory) / "ref.wav"
        reference.write_bytes(wav_bytes(b"\x00\x00" * 240))
        result = synthesize_voxcpm2("塔台", reference, api_key=KEY,
                                    open_fn=lambda request, timeout: FakeSSEResponse(events))
    require(result == pcm, "speech.audio.done must terminate a valid stream")


def test_vox_failures():
    with tempfile.TemporaryDirectory() as directory:
        reference = Path(directory) / "ref.wav"
        reference.write_bytes(wav_bytes(b"\x00\x00" * 240))
        cases = [
            [b"data: [DONE]", b""],
            [b'data: {"type":"speech.audio.delta","audio":""}', b"", b"data: [DONE]", b""],
            [b'data: {"type":"error","error":{"message":"bad voice"}}', b""],
            [b'data: {"type":"speech.audio.delta","audio":"AA=="}', b""],
        ]
        for events in cases:
            expect_error(lambda events=events: synthesize_voxcpm2(
                "bad", reference, api_key=KEY,
                open_fn=lambda request, timeout: FakeSSEResponse(events)))
        oversized = Path(directory) / "large.wav"
        oversized.write_bytes(b"\0" * (5 * 1024 * 1024 + 1))
        message = expect_error(lambda: synthesize_voxcpm2(
            "bad", oversized, api_key=KEY, open_fn=lambda request, timeout: FakeSSEResponse([])), "5 MiB")
        require("base64" not in message.lower(), "reference audio leaked in error")
        expect_error(lambda: synthesize_voxcpm2(
            "bad", reference, reference_text="  ", api_key=KEY,
            open_fn=lambda request, timeout: FakeSSEResponse([])), "reference_text")


def test_retry_and_missing_key():
    with tempfile.TemporaryDirectory() as directory:
        reference = Path(directory) / "ref.wav"
        reference.write_bytes(wav_bytes(b"\x00\x00" * 240))
        attempts = []

        def flaky(request, timeout):
            attempts.append(1)
            if len(attempts) == 1:
                raise OSError("temporary network failure")
            pcm = base64.b64encode(b"\x01\x02").decode()
            return FakeSSEResponse([
                f'data: {{"type":"speech.audio.delta","audio":"{pcm}"}}'.encode(),
                b"", b"data: [DONE]", b"",
            ])

        result = synthesize_voxcpm2("retry", reference, api_key=KEY, open_fn=flaky)
        require(result == b"\x01\x02", result)
        require(len(attempts) == 2, attempts)
        old = os.environ.pop("MODELBEST_API_KEY", None)
        try:
            expect_error(lambda: synthesize_voxcpm2("no key", reference, open_fn=flaky), "MODELBEST_API_KEY")
            expect_error(lambda: generate_narration(metadata(), open_fn=flaky), "MODELBEST_API_KEY")
        finally:
            if old is not None:
                os.environ["MODELBEST_API_KEY"] = old


def test_bird_profile_contract():
    content = json.dumps({
        "slogan": "湿地里的长脚猎手",
        "bodyText": "体长80–95cm，体重2–3kg，翼展约145cm",
        "status": "LC",
        "diet": "以小鱼、蛙类和水生昆虫为食。",
        "habitat": "湖泊、沼泽、稻田及河口湿地。",
        "identification": "颈腿修长，飞行时颈部缩起。",
        "threats": "湿地丧失和非法干扰。",
    }, ensure_ascii=False)

    requests = []
    def fake_open(request, timeout):
        requests.append(request)
        require(KEY.encode() not in request.data, "API key leaked into request body")
        require(request.headers["Authorization"] == f"Bearer {KEY}", "missing auth")
        return FakeJSONResponse({"choices": [{"message": {"content": content}}]})

    result = generate_bird_profile(metadata(), api_key=KEY, open_fn=fake_open)
    require(result["status"] == "LC" and result["slogan"] == "湿地里的长脚猎手", result)
    body = json.loads(requests[0].data)
    require("拉丁学名" in body["messages"][0]["content"] and
            "命名者" in body["messages"][0]["content"] and "命名年份" in body["messages"][0]["content"],
            "prompt must explicitly forbid Latin names and authority years")


def test_bird_profile_rejects_taxonomy():
    for forbidden in ("Cuculus canorus", "Linnaeus, 1758", "1984年"):
        content = json.dumps({
            "slogan": forbidden,
            "bodyText": "体长80–95cm",
            "status": "LC",
            "diet": "以小鱼为食。",
            "habitat": "湖泊湿地。",
            "identification": "颈腿修长。",
            "threats": "湿地丧失。",
        }, ensure_ascii=False)
        def fake_open(request, timeout):
            return FakeJSONResponse({"choices": [{"message": {"content": content}}]})
        expect_error(lambda: generate_bird_profile(metadata(), api_key=KEY, open_fn=fake_open),
                     "taxonomy")


def test_json_object_trailing_braces():
    require(_json_object('{"valid":true} }') == {"valid": True}, "one trailing brace should be tolerated")
    message = expect_error(lambda: _json_object('{"valid":true} trailing'), "trailing")
    require("trailing content: 'trailing'" in message,
            f"error must retain the actual trailing text: {message}")
    expect_error(lambda: _json_object('{"first":1} {"second":2}'), "trailing")


def migration_metadata():
    value = metadata()
    value.update({"currentDate": "2026-12-05", "towerCity": "杭州"})
    return value


def bird_reference_payload():
    return {
        "profile": {
            "slogan": "春天信使",
            "bodyText": "体长32–34cm，体重100–120g，翼展约55cm",
            "status": "LC",
            "diet": "主要捕食昆虫，也吃少量植物种子。",
            "habitat": "阔叶林、林缘、农田和山地灌木环境。",
            "identification": "灰色上体，下腹带斑纹，鸣声为重复的布谷声。",
            "threats": "栖息地变化与农药使用可能影响食物资源。",
        },
        "route": {
            "origin": {"label": "西伯利亚", "latitude": 60.0, "longitude": 100.0},
            "destination": {"label": "印度及东南亚", "latitude": 22.0, "longitude": 95.0},
            "stopovers": [
                {"label": "蒙古高原", "latitude": 47.0, "longitude": 105.0},
                {"label": "华中地区", "latitude": 30.0, "longitude": 112.0},
            ],
            "towerIndex": 1,
            "migrationWindow": "4–8月",
            "distanceText": "约2500km",
            "seasonalStatus": "南迁中",
            "movement": "migrant",
        },
        "tower": {"label": "杭州", "latitude": 30.2741, "longitude": 120.1551},
        "narration": "大杜鹃号，杭州塔台。联络建立。你的参考航线为西伯利亚至印度及东南亚，杭州为联络经停。请报告当前区域与飞行状态，保持频道畅通。",
    }


def reference_response(payload):
    return FakeJSONResponse({"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]})


def test_bird_reference_contract():
    requests = []

    def fake_open(request, timeout):
        requests.append(request)
        require(KEY.encode() not in request.data, "API key leaked into request body")
        require(request.headers["Authorization"] == f"Bearer {KEY}", "missing auth")
        return reference_response(bird_reference_payload())

    result = generate_bird_reference(migration_metadata(), api_key=KEY, open_fn=fake_open)
    require(set(result) == {"profile", "route", "tower", "narration"}, result.keys())
    require(result["profile"]["slogan"] == "春天信使", result)
    require(result["route"]["origin"]["label"] == "西伯利亚", result)
    require(result["route"]["destination"]["label"] == "印度及东南亚", result)
    require(len(result["route"]["stopovers"]) == 2, result)
    require(result["route"]["towerIndex"] == 1, result)
    require(result["route"]["migrationWindow"] == "4–8月", result)
    require(result["route"]["distanceText"] == "约2500km", result)
    require(result["route"]["seasonalStatus"] == "南迁中", result)
    require(result["route"]["movement"] == "migrant", result)
    require(result["tower"]["label"] == "杭州", result)
    require(result["narration"] == bird_reference_payload()["narration"], result)
    require("塔台" in result["narration"] and "大杜鹃" in result["narration"], result)
    require("杭州" in result["narration"], result)
    require(len(requests) == 1, "all migration data must use one MiniCPM request")
    body = json.loads(requests[0].data)
    instructions = json.loads(body["messages"][-1]["content"])
    require(instructions["requiredChineseName"] == "大杜鹃", instructions)
    require(instructions["currentDate"] == "2026-12-05", instructions)
    require(instructions["towerCity"] == "杭州", instructions)
    require("status" in instructions["requiredProfileFields"], instructions)
    require(body["model"] == "MiniCPM5-15B-A2.5B", body)
    require(body["stream"] is False, body)
    require(body["chat_template_kwargs"]["enable_thinking"] is False, body)
    prompt = body["messages"][0]["content"]
    for token in ("塔台", "AI 参考", "非观测轨迹", "requiredChineseName", "towerCity",
                  "origin", "destination", "stopovers", "towerIndex", "migrationWindow",
                  "distanceText", "seasonalStatus", "movement", "杭州", "不得重复或添加多余大括号",
                  "联络建立", "请报告", "参考航线", "保持频道畅通", "不超过6个字"):
        require(token in prompt, f"prompt lacks {token}")


def test_bird_reference_allows_tower_city_and_descriptive_origin_destination():
    payload = copy.deepcopy(bird_reference_payload())
    payload["tower"]["towerCity"] = "杭州"
    payload["narration"] = "大杜鹃号，杭州塔台。联络建立。典型起降地为西伯利亚与南亚，杭州为联络经停。请报告当前区域与飞行状态，保持频道畅通。"
    result = generate_bird_reference(migration_metadata(), api_key=KEY,
                                     open_fn=lambda request, timeout: reference_response(payload))
    require(result["tower"]["label"] == "杭州", result)
    require("典型起降地" in result["narration"], result)
    require("towerCity" not in result["tower"], "normalized tower must retain the existing schema")


def test_bird_reference_conservation_status_aliases():
    for value in ("易危", "VU（易危）", "VU(易危)", "易危（VU）"):
        payload = copy.deepcopy(bird_reference_payload())
        payload["profile"]["status"] = value
        result = generate_bird_reference(migration_metadata(), api_key=KEY,
                                         open_fn=lambda request, timeout: reference_response(payload))
        require(result["profile"]["status"] == "VU", f"status alias {value} was not normalized")


def test_bird_reference_retries_invalid_shape_once():
    requests = []
    responses = iter([
        {"profile": {}, "route": {"tower": {"label": "杭州", "latitude": 30.3, "longitude": 120.1}}},
        bird_reference_payload(),
    ])

    def fake_open(request, timeout):
        requests.append(request)
        return reference_response(next(responses))

    result = generate_bird_reference(migration_metadata(), api_key=KEY, open_fn=fake_open)
    require(result["tower"]["label"] == "杭州", result)
    require(result["narration"], "second response narration must be accepted")
    require(len(requests) == 2, f"invalid shape must retry exactly once, got {len(requests)}")
    prompt = json.loads(requests[1].data)["messages"][0]["content"]
    require("顶层必须且只能包含" in prompt, "retry prompt must require top-level fields")
    require("tower 必须位于 route 之外" in prompt, "retry prompt must forbid nested tower")


def test_resident_reference():
    payload = copy.deepcopy(bird_reference_payload())
    payload["route"]["movement"] = "resident"
    payload["route"]["migrationWindow"] = "全年"
    result = generate_bird_reference(migration_metadata(), api_key=KEY,
                                     open_fn=lambda request, timeout: reference_response(payload))
    require(result["route"]["movement"] == "resident", result)
    require(result["route"]["migrationWindow"] == "全年", result)


def test_bird_reference_validation():
    cases = []
    def case(change, fragment):
        payload = copy.deepcopy(bird_reference_payload())
        change(payload)
        cases.append((payload, fragment))

    case(lambda p: p.pop("tower"), "tower")
    case(lambda p: p["route"].update(towerIndex=5), "towerIndex")
    case(lambda p: p["route"]["origin"].update(latitude=91), "latitude")
    case(lambda p: p["route"]["destination"].update(longitude=181), "longitude")
    case(lambda p: p["tower"].update(latitude=float("nan")), "finite")
    case(lambda p: p["route"].pop("origin"), "origin")
    case(lambda p: p["route"].pop("destination"), "destination")
    case(lambda p: p["route"].update(movement="plane"), "movement")
    case(lambda p: p["route"]["origin"].update(label="大不列颠及北爱尔兰联合王国"), "concise")
    case(lambda p: p["route"].update(migrationWindow="全年"), "months")
    for months in ("0月", "13月", "4-8"):
        case(lambda p, value=months: p["route"].update(migrationWindow=value), "months")
    case(lambda p: p["route"].update(stopovers=[
        {"label": str(index), "latitude": float(index), "longitude": float(index)}
        for index in range(5)
    ]), "4")
    case(lambda p: p.update(narration=""), "narration")
    case(lambda p: p.update(narration="PERCH 塔台，杭州联络经停。"), "大杜鹃")
    case(lambda p: p.update(narration="PERCH 塔台，大杜鹃南迁中。"), "杭州")
    case(lambda p: p.update(narration="杭州塔台注意，大杜鹃当前为越冬期，杭州作为联络经停地。请报告所在区域与高度，保持安全间隔。"), "联络建立")
    for forbidden in ("大杜鹃号，杭州塔台。联络建立。请报告当前区域与飞行状态，跑道01可以起飞。",
                      "大杜鹃号，杭州塔台。联络建立。请报告当前区域与飞行状态，Mayday。",
                      "大杜鹃号，杭州塔台。联络建立。请报告当前区域与飞行状态，进入紧急状态。"):
        case(lambda p, text=forbidden: p.update(narration=text), "instruction")
    case(lambda p: p["profile"].update(status="EX"), "status")
    case(lambda p: p.update(unexpected=True), "unexpected")

    for payload, fragment in cases:
        def fake_open(request, timeout, payload=payload):
            return reference_response(payload)
        expect_error(lambda payload=payload, fake_open=fake_open: generate_bird_reference(
            migration_metadata(), api_key=KEY, open_fn=fake_open), fragment)


def landing_approach():
    return {
        "runway": "02", "altitudeM": 80, "distanceKm": 1.2,
        "groundSpeedKt": 24, "windDirection": "东南", "windSpeedMps": 3,
    }


def test_landing_reference_contract():
    payload = copy.deepcopy(bird_reference_payload())
    payload["narration"] = (
        "大杜鹃号，杭州塔台。当前高度80米，距阳台进近点1.2公里，地速24节，"
        "东南风3米每秒。允许降落阳台02号跑道，保持当前航向，落地后请报告。"
    )
    requests = []

    def fake_open(request, timeout):
        requests.append(request)
        return reference_response(payload)

    result = generate_landing_reference(migration_metadata(), landing_approach(),
                                        api_key=KEY, open_fn=fake_open)
    require(result["narration"] == payload["narration"], result["narration"])
    require("允许降落阳台02号跑道" in result["narration"], result["narration"])
    require("体长" not in result["narration"] and "体重" not in result["narration"],
            "landing narration must not become a species science lecture")
    require(len(requests) == 1, "landing reference must use one MiniCPM request")
    body = json.loads(requests[0].data)
    instructions = json.loads(body["messages"][-1]["content"])
    require(instructions["approach"] == landing_approach(), instructions)
    require(instructions["simulated"] is True, instructions)
    require(instructions["requiredMigration"]["origin"]["label"] == "西伯利亚", instructions)
    require(instructions["requiredMigration"]["destination"]["label"] == "印度及东南亚", instructions)
    require(instructions["requiredMigration"]["migrationWindow"] == "4–8月", instructions)
    prompt = body["messages"][0]["content"]
    for token in ("仿真进近数据", "阳台", "跑道", "允许降落", "高度", "地速", "不得声称真实传感器",
                  "tower 必须且只能包含 label/latitude/longitude", "latitude/longitude 为数值",
                  "profile 各字段均为字符串", "禁止数组或嵌套对象",
                  "slogan 不超过18字", "bodyText 不超过60字", "其余 profile 文本各不超过80字",
                  "distanceText 不超过32字", "seasonalStatus 不超过24字", "stopovers 最多4个",
                  "movement 只能为 migrant 或 resident", "migrationWindow 为包含1–12数字和‘月’的字符串",
                  "例如‘4–8月’", "origin 是典型繁殖地，destination 是典型越冬地",
                  "杭州阳台仅为经停引导点", "distanceText 必须是 origin 到 destination 的完整迁徙参考航程",
                  "不得把杭州写成起点或终点", "不得笼统写中国南方或杭州",
                  "必须使用具体地理名称，禁止‘北方繁殖地’‘南方越冬地’等泛称",
                  "requiredMigration 中的起点、终点和月份必须原样采用",
                  "不得使用 city/coordText/coordinates 或附加 approach 字段"):
        require(token in prompt, f"landing prompt lacks {token}")

    bad_destination = copy.deepcopy(payload)
    bad_destination["route"]["destination"] = {"label": "杭州", "latitude": 30.2741, "longitude": 120.1551}
    expect_error(lambda: generate_landing_reference(
        migration_metadata(), landing_approach(), api_key=KEY,
        open_fn=lambda request, timeout: reference_response(bad_destination)))
    generic_route = copy.deepcopy(payload)
    generic_route["route"]["origin"]["label"] = "北方繁殖地"
    generic_route["route"]["destination"]["label"] = "南方越冬地"
    expect_error(lambda: generate_landing_reference(
        migration_metadata(), landing_approach(), api_key=KEY,
        open_fn=lambda request, timeout: reference_response(generic_route)))

    for invalid in (
        "大杜鹃号，杭州塔台。高度80米。保持频道畅通。",
        "大杜鹃号，杭州塔台。真实传感器高度80米，允许降落杭州萧山机场02号跑道。",
        "大杜鹃号，杭州塔台。高度80米，地速24节，Mayday，允许降落阳台02号跑道。",
    ):
        bad = copy.deepcopy(payload)
        bad["narration"] = invalid
        expect_error(lambda bad=bad: generate_landing_reference(
            migration_metadata(), landing_approach(), api_key=KEY,
            open_fn=lambda request, timeout: reference_response(bad)))


def test_landing_reference_retries_invalid_migration_with_constraints():
    valid = copy.deepcopy(bird_reference_payload())
    valid["narration"] = (
        "大杜鹃号，杭州塔台。当前高度80米，距阳台进近点1.2公里，地速24节，"
        "东南风3米每秒。允许降落阳台02号跑道，保持当前航向，落地后请报告。"
    )
    invalid = copy.deepcopy(valid)
    invalid["route"]["origin"] = {"label": "蒙古高原", "latitude": 47.0, "longitude": 105.0}
    responses = iter([invalid, valid])
    requests = []

    def fake_open(request, timeout):
        requests.append(request)
        return reference_response(next(responses))

    result = generate_landing_reference(migration_metadata(), landing_approach(),
                                        api_key=KEY, open_fn=fake_open)
    require(result["route"]["origin"]["label"] == "西伯利亚", result)
    require(len(requests) == 2, f"invalid migration must retry once, got {len(requests)}")
    first = json.loads(requests[0].data)
    second = json.loads(requests[1].data)
    required = json.loads(first["messages"][-1]["content"])["requiredMigration"]
    require(required["origin"] == {"label": "西伯利亚", "latitude": 60.0, "longitude": 100.0}, required)
    require(required["destination"] == {"label": "印度及东南亚", "latitude": 22.0, "longitude": 95.0}, required)
    require("上一次输出未通过校验" in second["messages"][0]["content"], second["messages"][0]["content"])
    require("大杜鹃必须保留西伯利亚" in second["messages"][0]["content"], second["messages"][0]["content"])
    require(second["temperature"] == 0.1, second["temperature"])


def test_landing_reference_chaffinch_china_route():
    metadata = migration_metadata()
    metadata.update({"zh": "苍头燕雀", "scientific": "Fringilla coelebs"})
    payload = copy.deepcopy(bird_reference_payload())
    payload["route"] = {
        "origin": {"label": "西西伯利亚", "latitude": 60.0, "longitude": 82.0},
        "destination": {"label": "湖南", "latitude": 28.2, "longitude": 112.98},
        "stopovers": [
            {"label": "新疆天山", "latitude": 43.0, "longitude": 86.0},
            {"label": "内蒙古", "latitude": 43.5, "longitude": 116.0},
            {"label": "河北", "latitude": 38.0, "longitude": 115.0},
        ],
        "towerIndex": 3,
        "migrationWindow": "10–3月",
        "distanceText": "约5600公里",
        "seasonalStatus": "越冬经停中",
        "movement": "migrant",
    }
    payload["narration"] = (
        "苍头燕雀号，杭州塔台。当前高度80米，距阳台进近点1.2公里，地速24节，"
        "东南风3米每秒。允许降落阳台02号跑道，落地后请报告。"
    )
    requests = []

    def fake_open(request, timeout):
        requests.append(request)
        return reference_response(payload)

    result = generate_landing_reference(metadata, landing_approach(), api_key=KEY, open_fn=fake_open)
    require(result["route"] == payload["route"], result["route"])
    required = json.loads(requests[0].data)["messages"][-1]["content"]
    required = json.loads(required)["requiredMigration"]
    require(required["origin"] == payload["route"]["origin"], required)
    require(required["destination"] == payload["route"]["destination"], required)
    require(required["stopovers"] == payload["route"]["stopovers"], required)
    require(required["towerIndex"] == 3, required)

    invalid = copy.deepcopy(payload)
    invalid["route"]["origin"] = {"label": "欧洲", "latitude": 50.0, "longitude": 10.0}
    invalid["route"]["destination"] = {"label": "北非", "latitude": 30.0, "longitude": 10.0}
    invalid["route"]["stopovers"] = []
    invalid["route"]["towerIndex"] = 0
    expect_error(lambda: generate_landing_reference(
        metadata, landing_approach(), api_key=KEY,
        open_fn=lambda request, timeout: reference_response(invalid)), "苍头燕雀必须保留中国段")


def test_vox_mp3_rejected():
    with tempfile.TemporaryDirectory() as directory:
        reference = Path(directory) / "clone.mp3"
        reference.write_bytes(b"fake-mp3")
        expect_error(lambda: synthesize_voxcpm2(
            "塔台播报", reference, api_key=KEY,
            open_fn=lambda request, timeout: FakeSSEResponse([])), "WAV")


def main():
    run("JSON object trailing brace tolerance", test_json_object_trailing_braces)
    run("MiniCPM full bird reference and tower narration contract", test_bird_reference_contract)
    run("MiniCPM bird reference validation", test_bird_reference_validation)
    run("MiniCPM retries one invalid response shape", test_bird_reference_retries_invalid_shape_once)
    run("MiniCPM towerCity and descriptive route compatibility", test_bird_reference_allows_tower_city_and_descriptive_origin_destination)
    run("MiniCPM conservation status aliases", test_bird_reference_conservation_status_aliases)
    run("MiniCPM resident bird route", test_resident_reference)
    run("MiniCPM simulated balcony landing reference", test_landing_reference_contract)
    run("MiniCPM retries invalid migration with required route constraints", test_landing_reference_retries_invalid_migration_with_constraints)
    run("MiniCPM keeps the Common Chaffinch route through China", test_landing_reference_chaffinch_china_route)
    run("Vox MP3 reference rejected", test_vox_mp3_rejected)
    run("Vox ordinary clone without ref_text", test_vox_without_ref_text)
    run("narration request and response contract", test_narration_contract)
    run("narration structure validation", test_narration_validation)
    run("narration rejects unverified facts", test_narration_rejects_unverified_facts)
    run("bird profile API contract", test_bird_profile_contract)
    run("bird profile rejects Latin names and authority years", test_bird_profile_rejects_taxonomy)
    run("Vox WAV and SSE fragmentation", test_vox_wav_fragmentation)
    run("Vox bare PCM and request fields", test_vox_bare_pcm_and_request)
    run("Vox speech.audio.done terminator", test_vox_audio_done_event)
    run("Vox errors, empty stream and oversized reference", test_vox_failures)
    run("retry and missing API key", test_retry_and_missing_key)
    if FAILURES:
        for failure in FAILURES:
            print(f"FAIL: {failure}")
        raise SystemExit(1)
    print("ModelBest client checks passed without network access")


if __name__ == "__main__":
    main()
