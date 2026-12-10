# TX 上传状态 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将雷达右上状态从 `STBY / REC / AI` 拆分为 `STBY / REC / TX / AI`，让较长的音频上传阶段清晰可见。

**Architecture:** 只修改应用状态到雷达显示状态的映射及雷达配色，不改变内部录音、上传、重试、识别或播放状态机。沿用现有内置字体、右侧对齐和局部清除机制。

**Tech Stack:** C++17、PlatformIO、ESP32-S3、Python 3 主机验证脚本。

**Spec:** `docs/superpowers/specs/2026-11-30-authentic-radar-corners-design.md`；`docs/superpowers/specs/2026-11-28-birdnet-listen-design.md`

## Global Constraints

- `REC` 仅表示录音，`TX` 仅表示音频上传，`AI` 表示 BirdNET 识别；不得恢复 `LISTEN`。
- `REC=rgb565(70, 230, 130)`、`TX=rgb565(240, 190, 60)`、`AI=rgb565(255, 80, 70)`。
- 右上状态使用内置 3 号正体，`y=24`，右缘 `x=456`，状态切换只清理原文字区域。
- 保持上传期间 100ms 节流的雷达扫描，不修改音频、BirdNET、结果页或 GPIO18 行为。
- 不提交 `.superpowers/`；构建后恢复 `web/static/firmware` 的生成物变更。

## Review Focus

- 上传仍耗时约 25 秒：必须显示 `TX` 而不是继续显示 `REC`，由 `verify_app_birdnet.py` 和实机流程验证。
- 状态文字长度不同：`TX` 与 `REC` 切换不得残留字符或斜体，由 UI 场景断言和实机检查。
- 新增状态不能影响既有颜色与动画：`REC` 绿、`AI` 红及上传期间持续扫描由原断言和完整回归覆盖。

---

### Task 1: TX 状态映射与显示

**Files:**
- Modify: `tools/verify_app_birdnet.py`
- Modify: `tools/verify_birdnet_ui.py`
- Modify: `include/radar_ui.h`
- Modify: `src/app_birdnet.cpp`
- Modify: `src/radar_ui.cpp`

**Interfaces:**
- Consumes: 现有 `AppBirdnetState::{RECORDING,UPLOADING,INFERRING}` 和 `RadarState`。
- Produces: `RadarPhase::TX`；`radarPhase(UPLOADING)` 返回 `RadarPhase::TX`；`phaseName(TX)="TX"`；`phaseColor(TX)=rgb565(240,190,60)`。

- [ ] **Step 1: 写入失败验证**

在 `verify_app_birdnet.py` 中要求 `case UPLOADING: return RadarPhase::TX;`，继续禁止 `RadarPhase::LISTEN`。在 `verify_birdnet_ui.py` 的内置字体 stub 中识别 `TX`，新增 `RadarPhase::TX` 场景并断言文字、3 号字、`y=24`、右缘 `x=456` 和琥珀黄色，保留 REC 绿色与 AI 红色断言。

- [ ] **Step 2: 确认测试按预期失败**

Run: `.venv/bin/python tools/verify_app_birdnet.py`
Expected: FAIL，指出上传必须映射到独立的 `TX` 状态。

Run: `.venv/bin/python tools/verify_birdnet_ui.py`
Expected: 编译失败，`RadarPhase::TX` 尚未定义。

- [ ] **Step 3: 最小实现**

在 `RadarPhase` 的 `REC` 与 `AI` 之间加入 `TX`；仅把 `UPLOADING` 的显示映射改为 `TX`；在 `phaseName` 和 `phaseColor` 中分别加入 `"TX"` 和 `rgb565(240, 190, 60)`。不修改其他状态分支。

- [ ] **Step 4: 验证实现**

Run: `.venv/bin/python tools/verify_app_birdnet.py && .venv/bin/python tools/verify_birdnet_ui.py`
Expected: 两项均 PASS，无编译错误或断言失败。

### Task 2: 完整回归、构建与实机验收

**Files:**
- Modify: `docs/superpowers/specs/2026-11-30-authentic-radar-corners-design.md`
- Modify: `docs/superpowers/specs/2026-11-28-birdnet-listen-design.md`
- Verify: 上述全部源码与测试文件。

**Interfaces:**
- Consumes: Task 1 的 `RadarPhase::TX` 和现有 `serviceRadar` 回调。
- Produces: 可烧录的 `waveshare-amoled-2-16` 固件及可观察的 `REC → TX → AI` 流程。

- [ ] **Step 1: 同步文档并运行全部主机回归**

确认两份设计文档描述 `STBY / REC / TX / AI` 和 TX 琥珀黄色。

Run: `for test in tools/verify_*.py; do .venv/bin/python "$test" || exit 1; done`
Expected: 所有脚本 PASS。

- [ ] **Step 2: 构建、烧录并清理生成物**

Run: `./scripts/build-firmware.sh && .venv/bin/pio run -e waveshare-amoled-2-16 -t upload --upload-port /dev/cu.usbmodem3101 && git restore -- web/static/firmware && git diff --check`
Expected: 构建和上传成功，无空白错误；工作区不包含本次生成的 `web/static/firmware` 变更。

- [ ] **Step 3: 实机确认**

恢复真实 BirdNET 桥接，按 GPIO18 开始识别。观察右上依次显示绿色 `REC`、琥珀黄色 `TX`、红色 `AI`；TX 上传期间扫描余晖继续移动，无 `LISTEN`、重影、遮挡或卡住。
