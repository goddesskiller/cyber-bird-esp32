# 2423 种鸟完整资料匹配 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为全部 2423 种合成鸟匹配完整展示资料，并确保设备只在资料完整时进入结果页。

**Architecture:** 主机按精确学名、唯一英文名、16 个显式 AviList 别名解析贴纸与分类资料，并复用原 speciesIndex 的中文名和合成音。缓存生成与设备结果页都增加完整性边界，失败返回雷达而不是显示占位资料。

**Tech Stack:** Python 3、现有 BirdNET 主机桥接、C++17 ESP32-S3、SdFat、PlatformIO、现有 Python/C++ 测试。

**Spec:** `docs/superpowers/specs/2026-11-30-complete-bird-resources-design.md`

## Global Constraints

- 不过滤 2423 个物种，不修改合成音、`speciesIndex` 或 `species-map.json` 版本。
- 禁止模糊匹配、同属猜测和多候选猜测；别名显示匹配后的新版拉丁名与命名信息。
- “完整”仅指当前展示的中文名、拉丁名、命名者年份、贴纸和合成音。
- 不完整缓存不得写入或展示；失败返回纯雷达页。
- 保持 v1.0.0、BirdNET 状态机、播放阈值、雷达与 GPIO18 行为；不新增依赖。
- 未经用户明确要求，不执行 git commit 或 push，不提交 `.superpowers/` 或构建生成的 `web/static/firmware/` 变化。

## Review Focus

- 未知物种或英文名有多个候选时必须拒绝，不能猜一只鸟。
- 16 个别名必须显示新版拉丁名与命名者年份，同时保留原合成音索引。
- `camaroptera brachyura` 必须从本地中文名表补齐，不得显示英文占位。
- 空贴纸、空命名字段、无效 speciesIndex 或错误贴纸尺寸必须拒绝，不得进入结果页。
- 缓存缺失、下载失败、TF 错误、低置信度重试耗尽必须返回雷达，不出现“暂无资料”。

---

### Task 1: 主机资料解析与完整性验证

**Files:**
- Modify: `tools/birdnet_bridge.py`
- Test: `tools/verify_birdnet_bridge.py`

**Interfaces:**
- Produces: `resolve_species_resources(scientific_name, species_document, sticker_document) -> (species_row, sticker_row)`；`metadata_for()` 输出新版 `scientific`、本地 `zh`、对应 `authority` 和原 `speciesIndex`。
- Consumes: 现有 `_json_resource()`、`load_map()`、`include/bird_names_zh.h` 和 `include/bird_data.h` 的英文名。

- [ ] **Step 1: 写失败测试**

在 `tools/verify_birdnet_bridge.py` 增加：

- 精确匹配仍返回原条目。
- `troglodytes troglodytes` 通过唯一 `Eurasian wren` 英文名解析到 `Nannus troglodytes`。
- 逐一断言 16 个规范别名返回设计中的新版条目；例如 `parus minor → Parus cinereus`、`bubulcus ibis → Ardea ibis`。
- 英文名多候选与未知物种均抛出 `ValueError`。
- `camaroptera brachyura` 的 `zh` 为本地表中的 `绿背拱翅莺`。
- 别名结果的 `scientific` 为新版学名，`speciesIndex` 保持原索引。
- 缺中文名、缺 authority、无效 speciesIndex、空贴纸文件和错误 RGB565 字节数均拒绝生成缓存。

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv/bin/python -m unittest tools.verify_birdnet_bridge`

Expected: FAIL，缺少资源解析函数或仍生成占位资料。

- [ ] **Step 3: 实现资源解析与缓存校验**

在 `tools/birdnet_bridge.py`：

- 实现 `resolve_species_resources()`，顺序为精确学名、唯一英文名、16 个显式别名；只返回同时存在于 `species.json` 与 `stickers.json` 的条目。
- 从 `include/bird_data.h` 提取原英文 common name，仅接受唯一且完全相同的英文匹配。
- `metadata_for()` 使用匹配后的 `species_row["scientificName"]`、英文名和 authority；中文名按原 speciesIndex 读取 `include/bird_names_zh.h`，贴纸库中文名作为后备。
- `make_cache()` 在写文件前验证 `zh/scientific/authority/speciesIndex`、贴纸文件和 `RGB565_BYTES`，缺失时抛出 `ValueError`，不留下占位缓存。

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv/bin/python -m unittest tools.verify_birdnet_bridge`

Expected: 全部旧测试与新增测试通过。

- [ ] **Step 5: 验证 2423 种覆盖率**

运行一个只读脚本，对 `assets/species-map.json` 的每个条目调用 `resolve_species_resources()` 并检查本地中文名、authority 和贴纸文件；输出 `resolved=2423/2423`、`ambiguous=0`、`missing=0`。

Expected: 所有条目均解析成功，无缺失或多候选。

### Task 2: 设备缓存完整性与失败返回

**Files:**
- Modify: `src/app_birdnet.cpp`、`src/bird_cache.cpp`
- Test: `tools/verify_app_birdnet.py`、`tools/verify_bird_cache.py`

**Interfaces:**
- Consumes: Task 1 生成的完整缓存和 `cacheLookup(scientificName, mapVersion, entry)`。
- Produces: 只有 `CACHE_HIT` 且展示字段完整才进入 `RESULT`；其他情况返回 `RADAR_IDLE`。

- [ ] **Step 1: 写失败测试**

- 在 `tools/verify_app_birdnet.py` 要求 `acceptResult` 在播放和绘制前调用 `cacheLookup`，非 `CACHE_HIT` 时执行 `radarUiReset()`、`setState(RADAR_IDLE)` 并直接返回。
- 在 `tools/verify_bird_cache.py` 增加空 `zh/scientific/authority`、无效 `speciesIndex`、缺贴纸和错误 CRC 用例，均不得作为可展示缓存命中。

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv/bin/python tools/verify_app_birdnet.py && .venv/bin/python tools/verify_bird_cache.py`

Expected: FAIL，当前缺失缓存仍可进入结果页或缺字段未被拦截。

- [ ] **Step 3: 实现设备端边界**

- `acceptResult` 在低置信度重试判断后、播放前查询缓存；非 `CACHE_HIT` 时重置并返回 `RADAR_IDLE`，不调用播放或结果页。
- `cacheLookup` 在现有 CRC 校验后确认 `zh/scientific/authority` 非空且非 `暂无资料`、`speciesIndex >= 0`、`hasSticker` 为真，贴纸文件大小与 CRC 正确；否则返回对应缓存错误而非命中。
- 不改变原有重试、播放阈值、状态机其他分支和结果页布局。

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv/bin/python tools/verify_app_birdnet.py && .venv/bin/python tools/verify_bird_cache.py`

Expected: 两组测试全部通过，缺字段、坏贴纸与缓存失败均被拒绝。

### Task 3: 全量回归、构建与实机验收

**Files:**
- Verify: 上述实现及 `tools/verify_*.py`
- No new files.

**Interfaces:**
- Consumes: Task 1 与 Task 2 的完整资料链路。

- [ ] **Step 1: 运行全部现有回归**

Run: `for test in tools/verify_*.py; do .venv/bin/python "$test" || exit 1; done`

Expected: 全部脚本退出码为 0，无新增失败。

- [ ] **Step 2: 构建并烧录**

Run: `./scripts/build-firmware.sh && .venv/bin/pio run -e waveshare-amoled-2-16 -t upload --upload-port /dev/cu.usbmodem3101 && git restore -- web/static/firmware && git diff --check`

Expected: 构建成功、Flash Hash 校验通过，无生成物差异或空白错误。

- [ ] **Step 3: 实机抽查**

- 用暗绿绣眼鸟演示验证精确匹配结果页。
- 用 `parus minor` 和至少一个唯一英文名别名演示验证新版拉丁名、命名者年份、贴纸和原合成音一致。
- 模拟缓存失败，确认返回雷达且无“暂无资料”、错图、错音或扫描中断。

Expected: 所有展示字段齐全，别名贴纸与鸟叫一致，失败路径不进入结果页。
