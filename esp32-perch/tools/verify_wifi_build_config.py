#!/usr/bin/env python3
import json
import os
from pathlib import Path
import runpy
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


class FakeBuildEnv:
    def __init__(self):
        self.options = {}

    def StringifyMacro(self, value):
        return json.dumps(value, ensure_ascii=False)

    def Append(self, **options):
        self.options.update(options)


class WifiBuildConfigTests(unittest.TestCase):
    def run_config(self, env):
        build_env = FakeBuildEnv()
        with mock.patch.dict(os.environ, env, clear=True):
            runpy.run_path(str(ROOT / "tools" / "wifi_build_config.py"),
                           init_globals={"Import": lambda name: None, "env": build_env})
        return build_env

    def test_injects_router_credentials_from_environment(self):
        build_env = self.run_config({
            "PERCH_WIFI_SSID": "电磁波Studio",
            "PERCH_WIFI_PASSWORD": "not-a-real-password",
        })
        self.assertEqual(build_env.options["CPPDEFINES"], [
            ("PERCH_WIFI_SSID", '"电磁波Studio"'),
            ("PERCH_WIFI_PASSWORD", '"not-a-real-password"'),
        ])

    def test_credentials_default_to_empty_without_environment(self):
        build_env = self.run_config({})
        self.assertEqual(build_env.options["CPPDEFINES"], [
            ("PERCH_WIFI_SSID", '""'),
            ("PERCH_WIFI_PASSWORD", '""'),
        ])


if __name__ == "__main__":
    unittest.main()
