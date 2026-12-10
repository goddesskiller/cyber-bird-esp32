"""
一键生成浙江地区全量鸟类 TF 卡离线资源包（输出到 tf_card_ready/）：
  1. 中文字体 NotoSansSC.ttf + OFL.txt（放到 TF 卡根目录）
  2. 从 GBIF 获取浙江区域（27.0°N~31.2°N, 118.0°E~123.0°E）全部观测记录鸟类，
     与花叔 11,011 种鸟类贴纸库匹配，并发下载并转换为 224x224 RGB565 贴纸与中文资料
     （放到 TF 卡 /birds/<学名>/），支持断点续传。

拿到开发板后，把 tf_card_ready/ 里的全部内容直接拷贝到 FAT32 格式的 TF 卡根目录即可！
"""
from __future__ import annotations

import json
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import List, Tuple

WORKSPACE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKSPACE_ROOT))

from server.bird_assets import BirdCatalog, PERCH_ROOT, _download_bytes, _download_first

TF_OUT_DIR = WORKSPACE_ROOT / "tf_card_ready"
NOTO_FONT_URLS = [
    "https://cdn.jsdelivr.net/gh/emwstudio/esp32-perch@main/assets/fonts/NotoSansSC.ttf",
    "https://raw.githubusercontent.com/emwstudio/esp32-perch/main/assets/fonts/NotoSansSC.ttf",
]
GBIF_ZHEJIANG_URL = (
    "https://api.gbif.org/v1/occurrence/search"
    "?taxonKey=212&decimalLatitude=27.0,31.2&decimalLongitude=118.0,123.0"
    "&limit=0&facet=scientificName&facetLimit=1000"
)
GBIF_HANGZHOU_URL = (
    "https://api.gbif.org/v1/occurrence/search"
    "?taxonKey=212&decimalLatitude=29.2,30.6&decimalLongitude=118.3,120.9"
    "&limit=0&facet=scientificName&facetLimit=1000"
)


def prepare_font() -> None:
    TF_OUT_DIR.mkdir(parents=True, exist_ok=True)
    font_dst = TF_OUT_DIR / "NotoSansSC.ttf"
    ofl_src = PERCH_ROOT / "assets" / "fonts" / "OFL.txt"
    ofl_dst = TF_OUT_DIR / "OFL.txt"
    if ofl_src.exists() and not ofl_dst.exists():
        shutil.copy2(ofl_src, ofl_dst)

    if font_dst.exists() and font_dst.stat().st_size > 5_000_000:
        print(f"[font] 已存在 {font_dst.name} ({font_dst.stat().st_size / 1024 / 1024:.1f} MB)", flush=True)
        return

    print("[font] 正在下载 NotoSansSC.ttf (~17MB) ...", flush=True)
    data = _download_first(NOTO_FONT_URLS, timeout=180)
    font_dst.write_bytes(data)
    print(f"[font] 下载完成 ({len(data) / 1024 / 1024:.1f} MB)", flush=True)


def fetch_zhejiang_species(catalog: BirdCatalog) -> List[Tuple[str, int]]:
    """从 GBIF 拉取浙江地区观测记录鸟种，并与花叔贴纸库精确匹配。"""
    print("[gbif] 正在获取浙江地区鸟类观测名录 ...", flush=True)
    raw = _download_bytes(GBIF_ZHEJIANG_URL, timeout=30)
    counts = json.loads(raw.decode("utf-8"))["facets"][0]["counts"]

    matched: List[Tuple[str, int]] = []
    seen = set()
    for item in counts:
        parts = str(item.get("name", "")).split()
        if len(parts) < 2:
            continue
        binomial = f"{parts[0]} {parts[1]}".lower()
        if binomial in catalog.stickers_by_norm and binomial not in seen:
            seen.add(binomial)
            canonical = catalog.stickers_by_norm[binomial]["scientificName"]
            matched.append((canonical, int(item.get("count", 0))))
    print(f"[gbif] 匹配到浙江有贴纸鸟种共 {len(matched)} 种（按观测频次排序）", flush=True)
    return matched


def fetch_hangzhou_binomials() -> set:
    """从 GBIF 拉取杭州区域（29.2°N~30.6°N, 118.3°E~120.9°E）观测记录鸟种集合。"""
    print("[gbif] 正在获取杭州地区专属鸟类名录 ...", flush=True)
    raw = _download_bytes(GBIF_HANGZHOU_URL, timeout=30)
    counts = json.loads(raw.decode("utf-8"))["facets"][0]["counts"]
    hz = set()
    for item in counts:
        parts = str(item.get("name", "")).split()
        if len(parts) >= 2:
            hz.add(f"{parts[0]} {parts[1]}".lower())
    print(f"[gbif] 获取到杭州地区鸟类观测记录共 {len(hz)} 种", flush=True)
    return hz


def prepare_zhejiang_stickers(workers: int = 8) -> None:
    birds_out = TF_OUT_DIR / "birds"
    birds_out.mkdir(parents=True, exist_ok=True)

    catalog = BirdCatalog()
    catalog.ensure_huashu_index()
    species_list = fetch_zhejiang_species(catalog)
    hangzhou_set = fetch_hangzhou_binomials()

    total = len(species_list)
    ok_results = []
    failed = []
    hz_count = 0

    def worker(sci: str, obs_count: int):
        # 常见度分级：>=1000次观测 = ★★★公园常见；>=80次 = ★★郊野可见；<80次 = ★稀有偶见
        rarity = 3 if obs_count >= 1000 else (2 if obs_count >= 80 else 1)
        is_hz = sci.lower() in hangzhou_set
        info = catalog.prepare_bird_cache(
            sci, output_birds_dir=birds_out, rarity=rarity, hangzhou=is_hz
        )
        return sci, obs_count, rarity, is_hz, info

    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(worker, sci, cnt) for sci, cnt in species_list]
        for fut in as_completed(futures):
            done += 1
            try:
                sci, cnt, rarity, is_hz, info = fut.result()
                if info["hasSticker"]:
                    if is_hz:
                        hz_count += 1
                    ok_results.append((cnt, info["zh"], info["scientific"], info["speciesIndex"], info.get("synthTier", "exact"), rarity, is_hz))
                else:
                    failed.append(sci)
            except Exception as exc:
                failed.append(f"error: {exc}")
            if done % 100 == 0 or done == total:
                print(
                    f"[progress] {done}/{total} | 成功 {len(ok_results)} | 杭州鸟 {hz_count}",
                    flush=True,
                )

    # 导出浙江/杭州鸟类清单文件
    ok_results.sort(key=lambda x: x[0], reverse=True)
    tier_counts = {"exact": 0, "genus": 0, "family": 0, "order": 0, "fallback": 0}
    tier_labels = {
        "exact": "原种鸣声",
        "genus": "同属近亲鸣声",
        "family": "同科近似鸣声",
        "order": "同目近似鸣声",
        "fallback": "基础鸟鸣",
    }
    manifest_lines = [
        f"# 浙江地区本地离线鸟类贴纸清单（共 {len(ok_results)} 种，其中杭州可见 {hz_count} 种用于猜鸟游戏）",
        "# 格式: 排名 | 常见度 | 杭州 | 中文名(生僻字已注音) | 拉丁学名 | 鸣声来源",
        "",
    ]
    for rank, (cnt, zh, sci, sp_idx, tier, rarity, is_hz) in enumerate(ok_results, start=1):
        tier_counts[tier] = tier_counts.get(tier, 0) + 1
        stars = "★" * rarity
        hz_tag = "杭州" if is_hz else "浙江"
        synth_label = f"{tier_labels.get(tier, tier)}(#{sp_idx})"
        manifest_lines.append(f"{rank:03d} | {stars:<3} | {hz_tag} | {zh} | {sci} | {synth_label}")

    manifest_path = TF_OUT_DIR / "浙江鸟类清单.txt"
    manifest_path.write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")

    total_mb = sum(p.stat().st_size for p in birds_out.rglob("*") if p.is_file()) / (1024 * 1024)
    print(
        f"\n[done] 浙江 {len(ok_results)} 种鸟类已更新（杭州专属猜鸟题库：{hz_count} 种）！\n"
        f"       总计 {total_mb:.1f} MB -> {birds_out}",
        flush=True,
    )
    print(f"[done] 完整清单已保存至: {manifest_path}", flush=True)


if __name__ == "__main__":
    prepare_font()
    prepare_zhejiang_stickers(workers=8)
