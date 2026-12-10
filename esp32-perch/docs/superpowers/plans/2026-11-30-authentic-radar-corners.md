# 真实雷达四角显示 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用 SCAN/TGT/SIG 替换中文标题、MODEL/BirdNET 和 CONF，形成数据真实的雷达仪表界面。

**Architecture:** 继续复用 `src/radar_ui.cpp` 的内置字体辅助函数和 `RadarState::bestConfidence`，不新增状态机或依赖。`TGT` 由本轮是否已有 BirdNET 候选得出，`SIG` 复用当前最高置信率更新路径。

**Tech Stack:** ESP32-S3、Arduino_GFX、C++17、PlatformIO、现有 Python/C++ 主机回归测试。

**Spec:** `docs/superpowers/specs/2026-11-30-authentic-radar-corners-design.md`

## Global Constraints

- 不显示虚构距离，不改 BirdNET、录音、播放、结果页、扫描和 GPIO18 行为。
- 所有新增英文使用内置正体；小标识为 2 号字，主数值为 3 号字。
- 左缘 `x=24`、右缘 `x=456`；底部小标识在雷达刷新后绘制。
- 不新增依赖，不修改 v1.0.0 稳定固件，不提交 `.superpowers/` 或构建生成的 `web/static/firmware/` 变化。
- 未经用户明确要求，不执行 git commit 或 push。

## Review Focus

- 无候选时必须显示 `TGT 00` 与 `SIG 00%`，不能虚构目标。
- 首个候选后必须显示 `TGT 01`，后续候选只更新 `SIG`，目标数保持 `01`。
- `100%` 必须完整右对齐，不能截断或残留旧数字。
- `MODEL/CONF` 上移后必须在雷达刷新后绘制，避免局部遮挡。
- 左上 `10s` 与右上状态可见上沿一致，不能重新引入中文字体遮挡。

---

### Task 1: 用真实雷达元素替换三个角

**Files:**
- Modify: `src/radar_ui.cpp`
- Test: `tools/verify_birdnet_ui.py`

**Interfaces:**
- Consumes: `cornerText(x, y, size, color, text)`、`cornerRight(right, y, size, color, text)`、`RadarState::bestConfidence`。
- Produces: 左上 `SCAN/10s`、左下 `TGT/00|01`、右下 `SIG/00%..100%`；不新增函数或状态类型。

- [ ] **Step 1: 写失败测试**

在 `tools/verify_birdnet_ui.py` 的雷达段，使用现有 `hasBuiltIn()` 和 `builtInAt()` 断言：

- 存在 `SCAN`、`10s`、`TGT`、`00%`、`SIG`，不存在 `小鸟雷达`、`MODEL`、`BirdNET`、`CONF`。
- `SCAN` 为 `x=24,y=8,size=2`；`10s` 为 `x=24,y=24,size=3`。
- `TGT` 为 `x=24,y=416,size=2`；目标数为 `x=24,y=438,size=3`。
- `SIG` 为 `y=416,size=2` 且右缘 `456`；置信率为 `y=438,size=3` 且右缘 `456`。
- 现有 `0.72` 候选场景显示 `TGT 01 / SIG 72%`；将下一帧置信率改为 `0.83` 后显示 `TGT 01 / SIG 83%`。
- 增加 `100%` 帧，断言完整显示且右缘为 `456`；原中文字体和余晖测试保持通过。
- 另行调用 `radarUiReset()` 并绘制置信率为 `0.0` 的空状态，断言 `TGT 00 / SIG 00%`，证明无候选时不会虚构目标。

- [ ] **Step 2: 运行测试确认失败**

Run: `.venv/bin/python tools/verify_birdnet_ui.py`

Expected: FAIL，指出缺少 `SCAN/TGT/SIG`，或仍显示旧标题与 MODEL/CONF。

- [ ] **Step 3: 实现最小显示修改**

在 `src/radar_ui.cpp`：

- 用 `cornerText(24, 8, 2, C_TICK, "SCAN")` 和 `cornerText(24, 24, 3, R_TEXT, "10s")` 替换中文标题；当前 36°/秒对应 10 秒/圈。
- 用 `TGT` 替换 `MODEL`，用 `SIG` 替换 `CONF`，坐标和字号保持设计值，并继续在 `drawCardinals()` 后绘制小标识。
- 目标数由 `state.bestConfidence > 0.0f ? 1 : 0` 得出，以 `%02u` 显示 `00/01`，使用 3 号内置字体。
- 置信率格式改为 `%02d%%`，继续按 `state.bestConfidence` 更新、右对齐并只清理数值区域。
- 不修改 `RadarState`、BirdNET 状态机、阈值、扫描或结果页。

- [ ] **Step 4: 运行测试确认通过**

Run: `.venv/bin/python tools/verify_birdnet_ui.py`

Expected: `BirdNET UI checks passed`，包括 `00→01`、`00%→83%`、`100%` 右缘和透明余晖检查。

- [ ] **Step 5: 检查变更范围**

Run: `git diff --check && git diff -- src/radar_ui.cpp tools/verify_birdnet_ui.py`

Expected: 无空白错误；仅有本任务所需的雷达显示与测试变化。

### Task 2: 完整回归、烧录与实机验收

**Files:**
- Verify: `src/radar_ui.cpp`、`tools/verify_*.py`
- No new files.

**Interfaces:**
- Consumes: Task 1 的雷达显示实现。

- [ ] **Step 1: 运行全部现有回归**

Run: `for test in tools/verify_*.py; do .venv/bin/python "$test" || exit 1; done`

Expected: 所有脚本退出码为 0；无新增失败。

- [ ] **Step 2: 构建、烧录并清理生成物**

Run: `./scripts/build-firmware.sh && .venv/bin/pio run -e waveshare-amoled-2-16 -t upload --upload-port /dev/cu.usbmodem3101 && git restore -- web/static/firmware && git diff --check`

Expected: 构建成功，Flash Hash 校验通过，工作区无生成的固件差异或空白错误。

- [ ] **Step 3: 启动演示并实机检查**

Run: `BIRDNET_APP_DATA="$PWD/.superpowers/birdnet-cache/models" .venv/bin/python .superpowers/demo_result_bridge.py swinhoe`

Expected: 四角无遮挡、无重影；无候选时为 `TGT 00 / SIG 00%`，候选返回后变为 `TGT 01` 并同步刷新 `SIG`，扫描和结果页行为不变。


## 后续用户确认的调整

- 左上不再显示 `SCAN/10s`，改为 3 号内置字体的 `PERCH`，坐标 `x=24,y=24`。
- 雷达目标改为鸟形轮廓：身体、头部、翅膀和眼睛使用 4 个圆，喙与尾羽使用 2 个三角形；移除飞机式折线。
- `tools/verify_birdnet_ui.py` 同步验证 `PERCH`、鸟形图元数量、280 次网格/扫描画线，以及原有 TGT/SIG 和透明余晖行为。


## 后续动画与图标调整

- 用户确认不再需要鸟形目标图标，雷达仅保留网格、方位字母和扫描余晖。
- `micRecordWindow` 与 `linkSendPcm` 接受 `void (*onProgress)()` 回调；应用通过统一的 `serviceRadar()` 在录音、上传和 ACK 等待期间每 100ms 刷新雷达，内部状态机和协议不变。
