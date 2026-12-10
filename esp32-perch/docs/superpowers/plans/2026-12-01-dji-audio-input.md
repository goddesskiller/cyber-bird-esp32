# DJI Mic Mini 音频输入 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 在 Mac 桥接中增加 DJI USB 音频输入模式，以高质量 PCM 替换板载二次录音进行 BirdNET 识别。

**Architecture:** 仅修改 Mac 的 `birdnet_bridge.py`。默认 `device` 保持原行为；`PERCH_AUDIO_INPUT=dji` 时由 ffmpeg/avfoundation 录 4 秒并取前 3 秒，随后复用现有候选、缓存和结果协议。

**Tech Stack:** Python 3、BirdNET v2.4、ffmpeg、macOS avfoundation、现有 PBRD 串口桥。

**Spec:** `docs/superpowers/specs/2026-12-01-dji-audio-input-design.md`

## Global Constraints

- 默认 `PERCH_AUDIO_INPUT=device`，不改变现有用户行为。
- `PERCH_AUDIO_INPUT=dji` 使用 `PERCH_AVFOUNDATION_DEVICE`（默认 `:0`），输出恰好 288000 字节 PCM。
- 不修改 ESP32 固件、协议、阈值、候选筛选或结果页。
- 录音不足 3 秒或设备不可用必须明确失败，不得静默回退到板载输入。
- 不提交 `.superpowers/` 中的音频或诊断文件。

## Review Focus

- 未设置 DJI 模式：不得启动 ffmpeg，由默认路径测试覆盖。
- DJI 模式：必须调用正确输入设备并截取 3 秒，由 fake ffmpeg 测试覆盖。
- 短录音：必须报明确错误，由异常断言覆盖。
- 实际送入模型的音频：必须是 DJI 而不是板载副本，由 `process_recording` 测试覆盖。

---

### Task 1: DJI 可选输入与真实验证

**Files:**
- Modify: `tools/verify_birdnet_bridge.py`
- Modify: `tools/verify_app_birdnet.py`
- Modify: `tools/birdnet_bridge.py`
- Modify: `README.md`

**Interfaces:**
- Consumes: 现有 `process_recording(pcm)` 和 `read_wav_mono(path)`。
- Produces: `capture_external_pcm() -> bytes | None`；DJI 模式返回 288000 字节，默认模式返回 `None` 并继续使用设备 PCM。

- [x] **Step 1: 写失败测试**

添加默认模式不调用 ffmpeg、DJI 模式命令和 3 秒截取、短录音异常、以及 `process_recording` 将 DJI PCM 送入识别的测试。

- [x] **Step 2: 确认失败**

Run: `.venv/bin/python tools/verify_birdnet_bridge.py && .venv/bin/python tools/verify_app_birdnet.py`
Expected: FAIL，`capture_external_pcm` 和 DJI 选择逻辑尚不存在。

- [x] **Step 3: 最小实现**

增加 `capture_external_pcm`：默认返回 `None`；DJI 模式用 ffmpeg 录 4 秒并读取前 3 秒，少于 288000 字节则抛出明确错误。`process_recording` 优先使用非空外部 PCM，再复用现有识别与诊断流程。

- [x] **Step 4: 验证与全量回归**

Run: `.venv/bin/python tools/verify_birdnet_bridge.py && .venv/bin/python tools/verify_app_birdnet.py`
Expected: 两项 PASS。

Run: `for test in tools/verify_*.py; do .venv/bin/python "$test" || exit 1; done`
Expected: 全部 PASS。

- [x] **Step 5: 真实 DJI 验证**

使用 `PERCH_AUDIO_INPUT=dji PERCH_AVFOUNDATION_DEVICE=:0` 启动桥接，连续播放喜鹊原文件并按 GPIO18，确认识别为东方喜鹊且达到原实测约 93% 的水平，结果页和 `REC → TX → AI` 正常。README 写明两种输入模式及默认设备覆盖方法。
