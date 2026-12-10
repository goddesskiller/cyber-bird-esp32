#!/usr/bin/env python3
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zlib

from PIL import Image

from birdnet_bridge import _safe_name
from precache_birds import main, precache_species, resource_catalog, resource_species_names, valid_cache


PIXELS = bytes(100352)


def metadata_for(name, pixels=PIXELS):
    return {
        "formatVersion": 3,
        "zh": "测试鸟",
        "scientific": name.replace("_", " "),
        "matchScientific": name.replace("_", " "),
        "authority": "Tester",
        "authorityYear": "2026",
        "speciesIndex": 1,
        "stickerCrc": f"{zlib.crc32(pixels) & 0xFFFFFFFF:08x}",
    }


def write_cache(root, name, pixels=PIXELS, metadata=None):
    directory = Path(root) / _safe_name(name)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "sticker.rgb565").write_bytes(pixels)
    values = metadata if metadata is not None else metadata_for(name, pixels)
    (directory / "meta.txt").write_text(
        "\n".join(f"{key}={value}" for key, value in values.items()) + "\n",
        encoding="utf-8",
    )
    return {"directory": directory, "sticker": directory / "sticker.rgb565",
            "meta": directory / "meta.txt", "metadata": values}


class PrecacheTests(unittest.TestCase):
    def test_resource_list_covers_complete_sticker_library_not_lyrebird(self):
        species = {"species": [{"scientificName": "Lyrebird only"},
                               {"scientificName": "Bird without sticker"},
                               {"scientificName": "Extra bird"}]}
        stickers = {"stickers": [{"scientificName": "Lyrebird only", "file": "one.webp"},
                                 {"scientificName": "Extra bird", "file": "extra.webp"},
                                 {"scientificName": "Missing metadata", "file": "missing.webp"}]}
        with mock.patch("precache_birds._json_resource", side_effect=[species, stickers]):
            self.assertEqual(resource_species_names(), ["Lyrebird only", "Extra bird"])

    def test_library_chinese_name_invalidates_old_local_name(self):
        with tempfile.TemporaryDirectory() as directory:
            values = metadata_for("Alpha_test")
            values["zh"] = "本地旧名"
            write_cache(directory, "Alpha_test", metadata=values)

            def generate(name, output_root=None):
                updated = metadata_for(name)
                updated["zh"] = "贴纸库中文名"
                return write_cache(output_root, name, metadata=updated)

            report = precache_species(["Alpha_test"], output_root=directory,
                                      make_cache_fn=generate,
                                      chinese_names={"Alpha_test": "贴纸库中文名"})
            self.assertEqual(report["prepared"], 1)
            self.assertEqual(report["failed"], [])

    def test_local_source_generates_without_network_and_uses_library_chinese(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source"
            (source / "data").mkdir(parents=True)
            (source / "stickers").mkdir()
            species = {"species": [{
                "scientificName": "Local bird",
                "authority": "Tester, 2026",
                "names": {"en": "Local bird", "zh-Hans": "本地中文名"},
            }]}
            stickers = {"stickers": [{
                "scientificName": "Local bird", "file": "stickers/local.webp",
                "page": None, "license": "CC-BY-4.0",
            }]}
            (source / "data" / "species.json").write_text(json.dumps(species), encoding="utf-8")
            (source / "data" / "stickers.json").write_text(json.dumps(stickers), encoding="utf-8")
            Image.new("RGBA", (4, 4), (20, 80, 140, 255)).save(source / "stickers" / "local.webp")
            self.assertEqual(resource_catalog(source), [("Local bird", "本地中文名")])
            with mock.patch("birdnet_bridge._download", side_effect=AssertionError("network used")):
                report = precache_species(["Local bird"], output_root=Path(directory) / "output",
                                          source_root=source)
            self.assertEqual(report["prepared"], 1)
            self.assertEqual(report["failed"], [])
            metadata = dict(line.split("=", 1) for line in
                            (Path(directory) / "output" / "Local_bird" / "meta.txt")
                            .read_text(encoding="utf-8").splitlines())
            self.assertEqual(metadata["zh"], "本地中文名")
            self.assertTrue(metadata["sourceSnapshot"].startswith("local-"))

    def test_complete_cache_is_reused_without_download(self):
        with tempfile.TemporaryDirectory() as directory:
            write_cache(directory, "Alpha_test")
            generator = mock.Mock(side_effect=AssertionError("must not download"))
            report = precache_species(["Alpha_test"], output_root=directory,
                                      make_cache_fn=generator)
            self.assertEqual(report, {"total": 1, "ready": 1, "reused": 1,
                                      "prepared": 0, "failed": []})
            generator.assert_not_called()

    def test_invalid_cache_is_regenerated_and_revalidated(self):
        for corruption in ("short", "crc", "metadata"):
            with self.subTest(corruption=corruption), tempfile.TemporaryDirectory() as directory:
                if corruption == "short":
                    write_cache(directory, "Alpha_test", pixels=b"short")
                elif corruption == "crc":
                    values = metadata_for("Alpha_test")
                    values["stickerCrc"] = "00000000"
                    write_cache(directory, "Alpha_test", metadata=values)
                else:
                    values = metadata_for("Alpha_test")
                    values["authority"] = ""
                    write_cache(directory, "Alpha_test", metadata=values)
                generator = mock.Mock(side_effect=lambda name, output_root=None:
                                      write_cache(output_root, name))
                report = precache_species(["Alpha_test"], output_root=directory,
                                          make_cache_fn=generator)
                self.assertEqual(report["prepared"], 1)
                self.assertEqual(report["failed"], [])
                self.assertTrue(valid_cache(Path(directory) / "Alpha_test"))
                generator.assert_called_once_with("Alpha_test", output_root=Path(directory))

    def test_generated_cache_must_also_be_valid(self):
        with tempfile.TemporaryDirectory() as directory:
            generator = mock.Mock(side_effect=lambda name, output_root=None:
                                  write_cache(output_root, name, pixels=b"short"))
            report = precache_species(["Alpha_test"], output_root=directory,
                                      make_cache_fn=generator)
            self.assertEqual(report["ready"], 0)
            self.assertEqual(report["prepared"], 0)
            self.assertEqual(len(report["failed"]), 1)

    def test_one_failure_does_not_stop_other_species(self):
        with tempfile.TemporaryDirectory() as directory:
            def generate(name, output_root=None):
                if name == "Bad_one":
                    raise OSError("network down")
                return write_cache(output_root, name)

            report = precache_species(["Good_one", "Bad_one", "Other_good"],
                                      workers=2, output_root=directory, make_cache_fn=generate)
            self.assertEqual(report["total"], 3)
            self.assertEqual(report["ready"], 2)
            self.assertEqual(report["prepared"], 2)
            self.assertEqual(report["reused"], 0)
            self.assertEqual(len(report["failed"]), 1)
            self.assertEqual(report["failed"][0]["scientificName"], "Bad_one")
            self.assertIn("network down", report["failed"][0]["error"])

    def test_progress_is_reported_every_25_items(self):
        with tempfile.TemporaryDirectory() as directory:
            names = [f"Bird_{index:02d}" for index in range(26)]
            generator = lambda name, output_root=None: write_cache(output_root, name)
            with mock.patch("precache_birds.print") as output:
                precache_species(names, workers=1, output_root=directory,
                                 make_cache_fn=generator)
            messages = [str(call.args[0]) for call in output.call_args_list if call.args]
            self.assertTrue(any("25/26" in message for message in messages), messages)
            self.assertTrue(any("26/26" in message for message in messages), messages)

    def test_cli_rejects_invalid_worker_and_limit_values(self):
        for arguments in (["--workers", "0"], ["--workers", "9"], ["--limit", "-1"]):
            with self.subTest(arguments=arguments):
                with self.assertRaises(ValueError):
                    main(arguments)

    def test_cli_writes_failure_report_and_returns_one(self):
        result = {"total": 1, "ready": 0, "reused": 0, "prepared": 0,
                  "failed": [{"scientificName": "Bad_one", "error": "network down"}]}
        with tempfile.TemporaryDirectory() as directory:
            report_path = Path(directory) / "nested" / "report.json"
            with mock.patch("precache_birds.precache_species", return_value=result) as run:
                status = main(["--report", str(report_path)])
            self.assertEqual(status, 1)
            self.assertEqual(json.loads(report_path.read_text()), result)
            self.assertEqual(run.call_args.kwargs["workers"], 4)

    def test_cli_limit_selects_the_first_entries(self):
        result = {"total": 1, "ready": 1, "reused": 1, "prepared": 0, "failed": []}
        catalog = [("First_one", "第一种"), ("Second_one", "第二种")]
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch("precache_birds.resource_catalog", return_value=catalog), \
                    mock.patch("precache_birds.precache_species", return_value=result) as run:
                status = main(["--limit", "1", "--report", str(Path(directory) / "report.json")])
            self.assertEqual(status, 0)
            self.assertEqual(run.call_args.args[0], ["First_one"])


if __name__ == "__main__":
    unittest.main()
