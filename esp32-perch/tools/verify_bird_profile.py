#!/usr/bin/env python3
from copy import deepcopy
import sys

from bird_profile import profile_narration, profile_to_text, validate_profile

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


def valid_profile():
    return {
        "slogan": "湿地里的长脚猎手",
        "bodyText": "体长80–95cm，体重2–3kg，翼展约145cm",
        "status": "LC",
        "diet": "以小鱼、蛙类和水生昆虫为食。",
        "habitat": "湖泊、沼泽、稻田及河口湿地。",
        "identification": "颈腿修长，飞行时颈部缩起。",
        "threats": "湿地丧失和非法干扰。",
    }


def test_valid_profile_and_narration():
    profile = validate_profile(valid_profile())
    require(profile["status"] == "LC", profile)
    expected = ("大杜鹃。湿地里的长脚猎手。以小鱼、蛙类和水生昆虫为食。"
                "湖泊、沼泽、稻田及河口湿地。颈腿修长，飞行时颈部缩起。湿地丧失和非法干扰。")
    require(profile_narration("大杜鹃", profile) == expected, profile_narration("大杜鹃", profile))
    text = profile_to_text(profile)
    for field in ("slogan", "bodyText", "status", "diet", "habitat", "identification", "threats"):
        require(f"{field}=" in text, f"missing serialized field {field}")
    require("bodyText=体长80–95cm" in text, text)


def test_sparse_status_and_threats():
    for status in ("DD", "NE"):
        profile = valid_profile()
        profile["status"] = status
        profile["threats"] = "暂无可靠资料"
        validate_profile(profile)
        require("暂无可靠资料" not in profile_narration("大杜鹃", profile), "placeholder leaked into narration")


def test_invalid_profiles():
    cases = []
    profile = valid_profile()
    profile["status"] = "SAFE"
    cases.append(profile)
    profile = valid_profile()
    profile["slogan"] = ""
    cases.append(profile)
    profile = valid_profile()
    profile["bodyText"] = "x" * 61
    cases.append(profile)
    profile = valid_profile()
    profile["diet"] = "x" * 81
    cases.append(profile)
    profile = valid_profile()
    profile["extra"] = "invented"
    cases.append(profile)
    for index, profile in enumerate(cases):
        try:
            validate_profile(profile)
        except ValueError:
            continue
        failures.append(f"invalid profile case {index} was accepted")


def test_narration_limit_and_text_escaping():
    profile = valid_profile()
    profile["diet"] = "x" * 80
    profile["habitat"] = "x" * 80
    profile["identification"] = "x" * 80
    profile["threats"] = "x" * 80
    try:
        profile_narration("大杜鹃", profile)
    except ValueError as error:
        require("240" in str(error), error)
    else:
        failures.append("overlong narration was accepted")
    profile = valid_profile()
    profile["diet"] = "第一行\n第二行"
    require("第一行 第二行" in profile_to_text(profile), "newlines must be escaped in profile.txt")


def test_forbidden_taxonomy_and_long_utf8():
    for field, value in (
        ("slogan", "Cuculus canorus"),
        ("identification", "Linnaeus, 1758"),
        ("threats", "1984年已有记录"),
    ):
        profile = valid_profile()
        profile[field] = value
        try:
            validate_profile(profile, scientific="Cuculus canorus", authority="Linnaeus, 1758")
        except ValueError:
            continue
        failures.append(f"forbidden taxonomy was accepted: {field}={value}")
    profile = valid_profile()
    profile["narration"] = "鸟" * 240
    text = profile_to_text(profile)
    require(len(text.encode("utf-8")) > 256, "long UTF-8 fixture must exceed the old byte limit")


def main():
    run("valid profile and deterministic narration", test_valid_profile_and_narration)
    run("DD/NE and empty threats", test_sparse_status_and_threats)
    run("invalid profile rejection", test_invalid_profiles)
    run("narration length and text escaping", test_narration_limit_and_text_escaping)
    run("forbidden taxonomy and long UTF-8", test_forbidden_taxonomy_and_long_utf8)
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        sys.exit(1)
    print("bird profile checks passed")


if __name__ == "__main__":
    main()
