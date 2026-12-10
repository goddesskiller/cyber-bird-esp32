# DJI 手动起停录音 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 两次 GPIO18 控制 DJI 连续录音起止，并对整段录音取最佳 3 秒窗口，避免自动 REC 重试。

**Architecture:** ESP32 通过现有 LOG 帧发送 manual begin/end，状态机改为非阻塞手动录制；Mac 用 Popen 持续运行 ffmpeg，停止后分析重叠窗口并复用现有 RESULT/缓存流程。旧 PCM 自动流程仍保留用于兼容。

**Tech Stack:** C++17、ESP32-S3、Python 3、ffmpeg/avfoundation、BirdNET v2.4。

**Spec:** `docs/superpowers/specs/2026-12-01-manual-dji-capture-design.md`

## Global Constraints

- 第一次按键开始 REC，第二次停止；最短 3 秒，最长 30 秒自动停止。
- 不再上传板载 PCM，不再因低置信度自动重录。
- 保留现有 PBRD 帧格式、60% 阈值、候选筛选和结果页。
- 宿主以 1.5 秒步长分析 3 秒窗口并选最高分。
- 不提交 `.superpowers/` 诊断与录音。

## Review Focus

- 短按停止：必须取消而非进入 TX，由固件静态检查覆盖。
- 长录音：不能超过 30 秒，由自动停止路径覆盖。
- 多窗口：必须返回最高分而不是最后一窗，由 Python 测试覆盖。
- 取消/失败：必须清理 Popen 和临时文件，由宿主路径与回归检查。

---

### Task 1: 手动设备状态机

**Files:**
- Modify: `tools/verify_app_birdnet.py`
- Modify: `src/app_birdnet.cpp`

**Interfaces:**
- Produces: `app: manual record begin/end/cancel` 日志；REC→TX→AI 状态转换。

- [ ] **Step 1:** 更新静态验证，要求手动日志、3 秒最短、30 秒上限、250ms TX、无自动 retry。
- [ ] **Step 2:** 运行 `.venv/bin/python tools/verify_app_birdnet.py`，确认因旧自动流程失败。
- [ ] **Step 3:** 实现非阻塞手动状态机，保留结果和缓存路径。
- [ ] **Step 4:** 重跑应用检查，确认通过。

### Task 2: 宿主持续录音与多窗口识别

**Files:**
- Modify: `tools/verify_birdnet_bridge.py`
- Modify: `tools/birdnet_bridge.py`
- Modify: `README.md`

**Interfaces:**
- Produces: `recognize_long_pcm(pcm) -> Recognition`；`handle_device_log(frame)`；手动 Popen 起停与清理。

- [ ] **Step 1:** 添加日志分发、短录音异常、重叠窗口取最高分和停止后交付识别的测试。
- [ ] **Step 2:** 运行 `.venv/bin/python tools/verify_birdnet_bridge.py`，确认因缺少手动实现失败。
- [ ] **Step 3:** 实现持续 ffmpeg、取消清理、窗口识别和公共资源交付流程。
- [ ] **Step 4:** 运行全部 `tools/verify_*.py`，确认通过。

### Task 3: 构建与实机验收

**Files:**
- Verify: 上述源码、测试和文档。

- [ ] **Step 1:** 构建并烧录 `waveshare-amoled-2-16`，恢复 `web/static/firmware` 并执行 `git diff --check`。
- [ ] **Step 2:** 以 DJI 模式启动桥接，第一次按键录 6 秒、第二次停止，确认单次 `REC → TX → AI → RESULT`，没有自动 REC 重试。
