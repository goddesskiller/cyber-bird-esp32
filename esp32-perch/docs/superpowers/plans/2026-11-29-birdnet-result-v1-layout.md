# BirdNET 结果页 V1.0 风格与 TF 缓存实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 BirdNET 结果页改为 V1.0 风格的信息栏与全宽合成动画区，复用 TF 缓存并验证正确鸟种持续合成鸣叫。

**Architecture:** 保留 MacBook BirdNET 与资源桥，设备只接收识别结果及已验证缓存。结果页直接读取现有 `CacheEntry`，贴纸采用最近邻缩放；合成动画仅在确有合成音时刷新。

**Tech Stack:** ESP32-S3 Arduino/C++、GFX Library、FreeType、SdFat、Python 验证脚本、PlatformIO。

**Spec:** `docs/superpowers/specs/2026-11-29-birdnet-result-v1-layout-design.md`

## Global Constraints

- 不修改 v1.0.0 稳定版；工作分支为 `feature/birdnet-listen`。
- BirdNET 继续由 MacBook 运行；设备不下载或播放录音。
- 结果音量固定为 `BIRDNET_RESULT_VOLUME == 0.5f`。
- 仅显示命名者与命名年份，不虚构具体月日。
- 缓存继续使用 `meta.txt + sticker.rgb565`、CRC 校验和原子替换，不建立第二套格式。
- 自动触发及阶段日志属于临时诊断，正式提交前必须移除。

## Review Focus

- 窄文字位图：每行必须按实际宽度打包，防止倾斜和乱码；由 `tools/verify_chinese_text.py` 覆盖。
- 无合成音结果：旧动画不得覆盖标题、边框或提示；由 `tools/verify_app_birdnet.py` 覆盖。
- 零基物种索引：必须跳过合唱插槽；由 `tools/verify_app_birdnet.py` 覆盖。
- 缺失贴纸或资料：必须显示降级内容而非随机数据；由 `tools/verify_birdnet_ui.py` 覆盖。
- 短句结束：必须继续调度后续合成鸣叫；由 `tools/verify_chorus_solo.py` 和实机共同验证。

---

### Task 1: V1.0 风格结果页与贴纸缩放

**Files:**
- Modify: `include/result_ui.h`
- Modify: `src/result_ui.cpp`
- Test: `tools/verify_birdnet_ui.py`

**Interfaces:**
- Consumes: 现有 `CacheEntry`、`cacheReadSticker()`、`galaxyInit()`、`resultUiText()`。
- Produces: `RESULT_HEADER_H == 184`、`RESULT_STICKER_SIZE == 160`、`RESULT_ANIMATION_{X,Y,W,H} == {1,200,478,232}`；后续任务沿用相同布局。

- [ ] **Step 1: 写入会失败的布局回归断言**

在 `tools/verify_birdnet_ui.py` 中断言：左侧仅中文名、英文名和命名者；右侧位图位于 `(308,12)` 且为 `160×160`、无外框；动画采用参考图亮青色的 4px 边框并内收 1px，画布位于 `(5,204)` 且为 `470×224`；底部只有一行 BirdNET 置信度、缓存/播放状态与 GPIO18 提示；不再出现体长、月份、地点或署名栏目，完整作者与协议保留在 README 和 TF `sourceCredit`。

- [ ] **Step 2: 运行测试并确认 RED**

Run: `.venv/bin/python tools/verify_birdnet_ui.py`
Expected: 因仍为旧的左右资料栏和 224×224 面板而失败。

- [ ] **Step 3: 实现新布局与最近邻缩放**

在 `include/result_ui.h` 定义上述尺寸。`src/result_ui.cpp` 保持现有缓存格式，读取 `224×224` 像素后原地映射到 `160×160`：`src = (y * 224 / 160) * 224 + x * 224 / 160`。动画在外框内侧初始化，无合成音时不调用 `galaxyInit()`。底部仅绘制一行。

- [ ] **Step 4: 运行相关测试并确认 GREEN**

Run: `.venv/bin/python tools/verify_birdnet_ui.py && .venv/bin/python tools/verify_chinese_text.py && .venv/bin/python tools/verify_font_cache.py`
Expected: 全部通过，无编译错误或警告。

### Task 2: 正确物种与连续合成鸣叫

**Files:**
- Modify: `src/app_birdnet.cpp`
- Modify: `src/chorus.cpp`（仅在调度验证发现缺陷时）
- Test: `tools/verify_app_birdnet.py`
- Test: `tools/verify_chorus_solo.py`

**Interfaces:**
- Consumes: `LinkResult.speciesIndex`、`chorusSetSlot(int)`、`chorusSetMode(MODE_SOLO)`、`chorusTick()`。
- Produces: `chorusSetSlot(result.speciesIndex + 1)` 及 V1.0 `MODE_CHORUS` 单物种泊松调度；结果动画状态沿用 `s_resultHasSynthesis`。

- [ ] **Step 1: 保留并运行物种映射回归检查**

`tools/verify_app_birdnet.py` 必须断言 `chorusSetSlot(result.speciesIndex + 1)` 和 `s_state == RESULT && s_resultHasSynthesis`，同时确认无合成音时不会刷新旧画布。

Run: `.venv/bin/python tools/verify_app_birdnet.py`
Expected: PASS；若断言被移除则 FAIL。

- [ ] **Step 2: 添加 V1.0 单物种调度测试**

新建 `tools/verify_chorus_solo.py`，使用可控 `millis()` 和 Syrinx 桩，进入暗绿绣眼鸟对应插槽并选择 `MODE_CHORUS`。推进模拟时间，断言 V1.0 泊松调度产生后续 `syrinxNote()`，且物种保持 `zosterops_simplex`。

- [ ] **Step 3: 运行调度测试并按证据处理**

Run: `.venv/bin/python tools/verify_chorus_solo.py`
Expected: 连续两次鸣叫通过。若失败，仅修正导致后续短句未调度的根因，不改成音频文件播放。

- [ ] **Step 4: 运行结果相关全套检查**

Run: `.venv/bin/python tools/verify_app_birdnet.py && .venv/bin/python tools/verify_chorus_solo.py && .venv/bin/python tools/verify_audio_clock.py`
Expected: 全部通过，音量仍为 50%。

### Task 3: 清理、实机验收与正式固件

**Files:**
- Modify: `src/app_birdnet.cpp`（移除自动触发）
- Modify: `src/result_ui.cpp`（如仍有诊断日志则移除）
- Test: `tools/verify_*.py`
- Verify: `scripts/build-firmware.sh`、Web Serial 检查与生产构建

**Interfaces:**
- Consumes: Task 1 的布局与 Task 2 的连续独奏。
- Produces: 无自动演示代码的正式 GPIO18 固件和持续监听桥接。

- [ ] **Step 1: 移除诊断代码并检查差异**

删除启动 5 秒自动 `appBirdnetButton()` 和全部临时阶段日志；保留正常回归测试。恢复 `web/static/firmware/` 生成物，不提交调试二进制或 `.superpowers/` 本地缓存。

Run: `git diff --check && git status --short`
Expected: 无空白错误；仅包含计划内源码、测试和文档。

- [ ] **Step 2: 执行完整自动验证**

Run: `for test in tools/verify_*.py; do .venv/bin/python "$test" || exit 1; done`
Run: `./scripts/build-firmware.sh`
Run: Web Serial `svelte-check` 与生产构建（使用仓库既有命令）。
Expected: 全部通过，无新增失败。

- [ ] **Step 3: 实机验收**

刷入 `/dev/cu.usbmodem3101`，运行完整暗绿绣眼鸟演示与低置信度降级演示。确认：中文和英文无乱码；贴纸位于标题右侧；全宽动画连续；可听到至少两段合成鸣叫；底部仅一行；GPIO18 返回雷达；音量为 50%。随后移除演示并刷入正式固件，启动持续桥接。

- [ ] **Step 4: 提交正式修改**

复核 `git diff --check`、`git status --short` 和完整测试结果，仅暂存计划内文件并提交。不得提交 `.superpowers/` 或 `web/static/firmware/` 调试生成物。
