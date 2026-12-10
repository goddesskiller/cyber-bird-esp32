"""
鸟类元数据与花叔贴纸（huashu-bird-sticker）管理工具
生成与 ESP32-S3 端 bird_cache.cpp 100% 兼容的 meta.txt 与 224x224 RGB565 sticker.rgb565。
"""
from __future__ import annotations

import io
import json
import os
import re
import struct
import urllib.request
import zlib
from pathlib import Path
from typing import Dict, Optional, Tuple

from PIL import Image, ImageOps

from server.zh_pinyin import annotate_rare_pinyin

WORKSPACE_ROOT = Path(__file__).resolve().parents[1]
PERCH_ROOT = WORKSPACE_ROOT / "esp32-perch"
SPECIES_MAP_PATH = PERCH_ROOT / "assets" / "species-map.json"
CACHE_DIR = Path(__file__).resolve().parent / "cache"
BIRDS_CACHE_DIR = CACHE_DIR / "birds"

DATA_SNAPSHOT = "fb4463b12e2d93c7dfc4335a1fc92203fb9173df"
HUASHU_CDN_ROOT = f"https://cdn.jsdelivr.net/gh/alchaincyf/huashu-bird-sticker@{DATA_SNAPSHOT}"
HUASHU_RAW_ROOT = f"https://raw.githubusercontent.com/alchaincyf/huashu-bird-sticker/{DATA_SNAPSHOT}"
STICKERS_URLS = [
    f"{HUASHU_CDN_ROOT}/data/stickers.json",
    f"{HUASHU_RAW_ROOT}/data/stickers.json",
]
SPECIES_URLS = [
    f"{HUASHU_CDN_ROOT}/data/species.json",
    f"{HUASHU_RAW_ROOT}/data/species.json",
]

RGB565_BYTES = 224 * 224 * 2


def safe_scientific_name(name: str) -> str:
    """与 ESP32 端 bird_cache.cpp scientificPathName() 保持完全一致。"""
    out = []
    sep = False
    for ch in name.strip():
        if ch.isalnum() or ch in ("_", ".", "-"):
            out.append(ch)
            sep = False
        elif not sep:
            out.append("_")
            sep = True
    return "".join(out)[:47]


def normalize_scientific(name: str) -> str:
    return re.sub(r"\s+", " ", name.replace("_", " ").strip()).lower()


def _download_bytes(url: str, timeout: int = 30) -> bytes:
    """优先直连（避免本地代理异常时卡死），失败时回退系统默认。"""
    req = urllib.request.Request(url, headers={"User-Agent": "esp32-perch-dual/1.0"})
    opener_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener_direct.open(req, timeout=timeout) as resp:
            return resp.read()
    except Exception:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()


def _download_first(urls, timeout: int = 30) -> bytes:
    last_err = None
    for url in urls:
        try:
            return _download_bytes(url, timeout=timeout)
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"所有镜像下载失败: {last_err}")


def rgb565_from_image_bytes(data: bytes, background: Tuple[int, int, int] = (16, 62, 82)) -> bytes:
    with Image.open(io.BytesIO(data)) as source:
        source = source.convert("RGBA")
        fitted = ImageOps.contain(source, (224, 224), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (224, 224), (*background, 255))
        canvas.alpha_composite(
            fitted,
            ((224 - fitted.width) // 2, (224 - fitted.height) // 2),
        )
        rgb = canvas.convert("RGB")
    output = bytearray(RGB565_BYTES)
    for idx, (r, g, b) in enumerate(rgb.getdata()):
        val = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
        struct.pack_into("<H", output, idx * 2, val)
    return bytes(output)


class BirdCatalog:
    def __init__(self) -> None:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        BIRDS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self.map_version, self.lyrebird_index = self._load_species_map()
        self.species_by_norm: Dict[str, dict] = {}
        self.stickers_by_norm: Dict[str, dict] = {}
        self.lyrebird_by_genus: Dict[str, int] = {}
        self.lyrebird_by_family: Dict[str, int] = {}
        self.lyrebird_by_order: Dict[str, int] = {}
        self._loaded_huashu = False

    def _load_species_map(self) -> Tuple[str, Dict[str, int]]:
        data = json.loads(SPECIES_MAP_PATH.read_text(encoding="utf-8"))
        mapping: Dict[str, int] = {}
        for entry in data.get("entries", []):
            sci = normalize_scientific(entry["scientificName"])
            mapping[sci] = int(entry["speciesIndex"])
        return str(data["mapVersion"]), mapping

    def ensure_huashu_index(self) -> None:
        if self._loaded_huashu:
            return
        species_file = CACHE_DIR / "species.json"
        stickers_file = CACHE_DIR / "stickers.json"
        if not species_file.exists():
            print("[assets] 正在下载 huashu-bird-sticker species.json ...", flush=True)
            species_file.write_bytes(_download_first(SPECIES_URLS, timeout=60))
        if not stickers_file.exists():
            print("[assets] 正在下载 huashu-bird-sticker stickers.json ...", flush=True)
            stickers_file.write_bytes(_download_first(STICKERS_URLS, timeout=60))

        species_rows = json.loads(species_file.read_text(encoding="utf-8")).get("species", [])
        sticker_rows = json.loads(stickers_file.read_text(encoding="utf-8")).get("stickers", [])
        self.species_by_norm = {
            normalize_scientific(row["scientificName"]): row
            for row in species_rows
            if row.get("scientificName")
        }
        self.stickers_by_norm = {
            normalize_scientific(row["scientificName"]): row
            for row in sticker_rows
            if row.get("scientificName") and row.get("file")
        }
        # 构建 Lyrebird 2423 种鸟的 属/科/目 近亲声学索引，让全部鸟种都能合成符合其科属特征的鸣叫
        self.lyrebird_by_genus.clear()
        self.lyrebird_by_family.clear()
        self.lyrebird_by_order.clear()
        for norm_sci, sp_idx in self.lyrebird_index.items():
            genus = norm_sci.split(" ")[0]
            self.lyrebird_by_genus.setdefault(genus, sp_idx)
            row = self.species_by_norm.get(norm_sci)
            if row and isinstance(row.get("taxonomy"), dict):
                fam = str(row["taxonomy"].get("family", "")).strip().lower()
                order = str(row["taxonomy"].get("order", "")).strip().lower()
                if fam:
                    self.lyrebird_by_family.setdefault(fam, sp_idx)
                if order:
                    self.lyrebird_by_order.setdefault(order, sp_idx)
        self._loaded_huashu = True
        print(
            f"[assets] 已加载物种索引 {len(self.species_by_norm)} 条，贴纸索引 {len(self.stickers_by_norm)} 条",
            flush=True,
        )

    def lookup_species_index(self, scientific_name: str) -> int:
        idx, _tier = self.lookup_species_index_with_tier(scientific_name)
        return idx

    def lookup_species_index_with_tier(self, scientific_name: str) -> Tuple[int, str]:
        """4 级生物声学匹配：exact(原种) -> genus(同属) -> family(同科) -> order(同目)。"""
        norm = normalize_scientific(scientific_name)
        if norm in self.lyrebird_index:
            return self.lyrebird_index[norm], "exact"
        genus = norm.split(" ")[0] if norm else ""
        if genus in self.lyrebird_by_genus:
            return self.lyrebird_by_genus[genus], "genus"
        row = self.species_by_norm.get(norm)
        if row and isinstance(row.get("taxonomy"), dict):
            fam = str(row["taxonomy"].get("family", "")).strip().lower()
            if fam in self.lyrebird_by_family:
                return self.lyrebird_by_family[fam], "family"
            order = str(row["taxonomy"].get("order", "")).strip().lower()
            if order in self.lyrebird_by_order:
                return self.lyrebird_by_order[order], "order"
        # 极少数分类变更未命中的兜底（远东山雀 #0）
        return 0, "fallback"

    def prepare_bird_cache(
        self,
        scientific_name: str,
        fallback_en: str = "",
        output_birds_dir: Optional[Path] = None,
        rarity: int = 2,
        hangzhou: bool = False,
    ) -> dict:
        """
        确保指定鸟种的 meta.txt 和 sticker.rgb565 已生成在目标目录中，并返回元数据字典。
        """
        self.ensure_huashu_index()
        norm = normalize_scientific(scientific_name)
        sp_row = self.species_by_norm.get(norm, {})
        st_row = self.stickers_by_norm.get(norm)

        canonical_sci = sp_row.get("scientificName") or scientific_name.replace("_", " ").strip()
        safe_name = safe_scientific_name(canonical_sci)
        names = sp_row.get("names", {}) if isinstance(sp_row.get("names"), dict) else {}
        zh_raw = names.get("zh-Hans") or names.get("zh") or fallback_en or canonical_sci
        zh = annotate_rare_pinyin(zh_raw)
        en = names.get("en") or fallback_en or canonical_sci

        authority = str(sp_row.get("authority") or "AviList").strip()
        year_match = re.search(r"(1[789]\d{2}|20\d{2})", authority)
        authority_year = year_match.group(1) if year_match else "2024"
        if not authority or authority == "暂无资料":
            authority = en

        species_idx, synth_tier = self.lookup_species_index_with_tier(canonical_sci)

        birds_root = output_birds_dir or BIRDS_CACHE_DIR
        bird_dir = birds_root / safe_name
        bird_dir.mkdir(parents=True, exist_ok=True)
        meta_path = bird_dir / "meta.txt"
        sticker_path = bird_dir / "sticker.rgb565"

        has_sticker = False
        sticker_crc = "00000000"

        if sticker_path.exists() and sticker_path.stat().st_size == RGB565_BYTES:
            raw_rgb565 = sticker_path.read_bytes()
            sticker_crc = f"{zlib.crc32(raw_rgb565) & 0xFFFFFFFF:08x}"
            has_sticker = True
        elif st_row and st_row.get("file"):
            sticker_rel = str(st_row["file"]).lstrip("/")
            sticker_urls = [
                f"{HUASHU_CDN_ROOT}/{sticker_rel}",
                f"{HUASHU_RAW_ROOT}/{sticker_rel}",
            ]
            try:
                img_bytes = _download_first(sticker_urls, timeout=30)
                raw_rgb565 = rgb565_from_image_bytes(img_bytes)
                sticker_path.write_bytes(raw_rgb565)
                sticker_crc = f"{zlib.crc32(raw_rgb565) & 0xFFFFFFFF:08x}"
                has_sticker = True
            except Exception as exc:
                print(f"[assets] 贴纸下载失败 ({canonical_sci}): {exc}", flush=True)

        meta_lines = [
            "formatVersion=3",
            f"mapVersion={self.map_version}",
            f"scientific={canonical_sci}",
            f"matchScientific={canonical_sci}",
            f"zh={zh}",
            f"en={en}",
            f"authority={authority}",
            f"authorityYear={authority_year}",
            f"speciesIndex={species_idx}",
            f"synthTier={synth_tier}",
            f"rarity={max(1, min(3, int(rarity)))}",
            f"hangzhou={1 if hangzhou else 0}",
            f"stickerCrc={sticker_crc}",
            "stickerCredit=huashu-bird-sticker (CC BY 4.0)",
            "sourceCredit=AviList / IOC World Bird List",
        ]
        meta_text = "\n".join(meta_lines) + "\n"
        meta_path.write_text(meta_text, encoding="utf-8")

        return {
            "safeName": safe_name,
            "scientific": canonical_sci,
            "zh": zh,
            "en": en,
            "authority": authority,
            "authorityYear": authority_year,
            "speciesIndex": species_idx,
            "synthTier": synth_tier,
            "hasSticker": has_sticker,
            "stickerCrc": sticker_crc,
            "metaPath": str(meta_path),
            "stickerPath": str(sticker_path),
        }
