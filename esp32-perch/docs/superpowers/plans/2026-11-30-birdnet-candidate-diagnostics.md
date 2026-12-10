# BirdNET 候选筛选与录音诊断 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 使用前五名候选优先选择资料库支持的鸟种，并保存每次真实录音及候选结果以定位识别波动。

**Architecture:** 在 Mac 的 `birdnet_bridge.py` 中扩展候选转换和诊断落盘，ESP32 协议字段不变，识别、重试、资源准备和播放统一采用 60% 阈值。筛选结合现有 `lookup_species_index` 与贴纸资料完整性，无合资格候选时保留原始第一名作为不可播放回退。

**Tech Stack:** Python 3、BirdNET v2.4 FP32、NumPy、unittest、现有 PBRD 串口桥接。

**Spec:** `docs/superpowers/specs/2026-11-30-birdnet-candidate-diagnostics-design.md`

## Global Constraints

- 请求 `top_k=5`，排除非鸟类，优先选择有合成音或贴纸及中文资料完整的最高置信度鸟种。
- 贴纸资料完整但无合成音的鸟允许 `speciesIndex=-1` 并显示“暂无合成音”；缺贴纸或缺中文资料不得显示残缺页面。
- 无合资格候选时回退到原始第一名，保持现有重试和拒绝路径。
- 分数相差不超过 2 个百分点时优先有中国分布资料的候选；分差更大保留最高分。
- 资料下载最多尝试三次并复用本地缓存，缺资料仍不得展示残缺页面。
- 不修改模型、100ms 预热、3 秒窗口或 ESP32 协议；按用户决定统一采用 60% 接受阈值。
- 每次真实录音保存 48kHz/16-bit/mono WAV 和候选 JSON；默认目录为 `.superpowers/birdnet-diagnostics/`。
- 不提交 `.superpowers/`；构建后恢复 `web/static/firmware` 生成物。

## Review Focus

- 非鸟类置信度高于鸟种：必须跳过非鸟类，由候选筛选测试覆盖。
- 珠颈斑鸠置信度 71.89%、其他可合成鸟种仅 1.91%：必须保留珠颈斑鸠并显示暂无合成音，不得替换鸟种。
- 真实鸟类但缺贴纸或中文资料：不得显示残缺页面，由资源完整性检查与缓存校验共同覆盖。
- 所有候选均不受支持：不得误播，由回退测试覆盖。
- 模型调用异常：原始 WAV 仍须保留，由诊断 helper 的空结果路径和实机检查覆盖。
- 新增 `candidates` 不得改变串口协议：由现有应用、链接和桥接回归共同覆盖。

---

### Task 1: 前五名候选与资料库筛选

**Files:**
- Modify: `tools/verify_birdnet_bridge.py`
- Modify: `tools/birdnet_bridge.py`

**Interfaces:**
- Consumes: `MODEL.predict(...)` 的结构化结果和 `lookup_species_index(scientific_name, mapping)`。
- Produces: `Recognition.candidates: list[dict]`；`recognition_from_predictions(predictions) -> Recognition`；`recognize_pcm(pcm) -> Recognition`，模型调用使用 `top_k=5`。

- [ ] **Step 1: 写入失败测试**

新增测试：非鸟类 0.99、资料库内 `Pica pica` 0.82、其他候选若干，断言选择 `Pica pica` 且保留全部候选；另测全部不受支持时回退原始第一名。用 fake MODEL 断言 `recognize_pcm` 传入 `top_k=5`。

- [ ] **Step 2: 确认失败原因**

Run: `.venv/bin/python tools/verify_birdnet_bridge.py`
Expected: FAIL，当前实现仍直接取 `rows[0]`，并且没有 `candidates`。

- [ ] **Step 3: 最小实现**

为 `Recognition` 增加默认空列表的 `candidates`；把结构化行转换为候选字典，优先选择支持候选的最高置信度，无支持候选时回退第一行；将模型调用改为 `top_k=5`。保持现有 `Recognition` 前五个位置参数兼容。

- [ ] **Step 4: 验证**

Run: `.venv/bin/python tools/verify_birdnet_bridge.py`
Expected: 全部测试 PASS。

### Task 2: 真实录音诊断与完整验证

**Files:**
- Modify: `tools/verify_birdnet_bridge.py`
- Modify: `tools/birdnet_bridge.py`
- Modify: `tools/verify_app_birdnet.py`
- Modify: `tools/verify_bird_cache.py`
- Modify: `src/bird_cache.cpp`

**Interfaces:**
- Consumes: Task 1 的 `Recognition.candidates` 和 `process_recording(pcm)`。
- Produces: `save_recording_diagnostics(pcm, recognition, directory=None) -> (wav_path, json_path)`；识别异常时允许 `recognition=None`；`process_recording` 调用诊断保存后继续原有缓存与结果流程；贴纸完整的 `speciesIndex=-1` 鸟种可进入暂无合成音结果页。

- [ ] **Step 1: 写入失败测试**

在临时目录中通过 `PERCH_DIAGNOSTICS_DIR` 调用真实 `process_recording`，mock 模型结果、缓存命中和发送结果，断言生成一份 3 秒 WAV 和含五个候选的 JSON；直接测试 `recognition=None` 时仍保存 WAV 和空选择。静态检查 `process_recording` 包含诊断保存调用。

- [ ] **Step 2: 确认失败原因**

Run: `.venv/bin/python tools/verify_birdnet_bridge.py && .venv/bin/python tools/verify_app_birdnet.py`
Expected: FAIL，`save_recording_diagnostics` 尚不存在，流程未保存诊断。

- [ ] **Step 3: 最小实现**

实现 48kHz/16-bit/mono WAV 写入和 JSON 落盘；JSON 包含 `selected`、`candidates` 和 WAV 文件名。`process_recording` 在模型成功或失败后均保存诊断，终端摘要保持只读选择字段，随后继续现有缓存和 `send_result` 流程。

- [ ] **Step 4: 验证并运行全量回归**

Run: `.venv/bin/python tools/verify_birdnet_bridge.py && .venv/bin/python tools/verify_app_birdnet.py`
Expected: 两项 PASS。

Run: `for test in tools/verify_*.py; do .venv/bin/python "$test" || exit 1; done`
Expected: 全部 PASS。

- [ ] **Step 5: 为实机发现的筛选缺陷写失败测试**

增加珠颈斑鸠 71.89% 与苔原天鹅 1.91% 的候选场景，断言保留珠颈斑鸠；增加无贴纸资料鸟种不得替换掉合资格候选的场景。验证 `Streptopelia chinensis → Spilopelia chinensis` 映射、中文名和 `speciesIndex=-1` 元数据，并将设备缓存检查改为接受 -1、拒绝小于 -1。

- [ ] **Step 6: 确认修复前失败**

Run: `.venv/bin/python tools/verify_birdnet_bridge.py && .venv/bin/python tools/verify_bird_cache.py`
Expected: FAIL，当前会误选低置信度鸟种，且主机和设备均拒绝 -1 的完整缓存。

- [ ] **Step 7: 实现资源导向筛选与暂无合成音结果页**

候选只排除非鸟类；有合成音或贴纸资料完整的鸟种才参与择优。加入珠颈斑鸠分类别名，主机与设备接受资料完整的 -1 缓存，不虚构合成音。缺资料仍不得展示残缺页面。

- [ ] **Step 8: 回归、构建与烧录**

Run: `for test in tools/verify_*.py; do .venv/bin/python "$test" || exit 1; done`
Expected: 全部 PASS。

Run: `./scripts/build-firmware.sh && .venv/bin/pio run -e waveshare-amoled-2-16 -t upload --upload-port /dev/cu.usbmodem3101 && git restore -- web/static/firmware && git diff --check`
Expected: 构建、上传和校验成功。

- [ ] **Step 9: 实机确认**

重启真实桥接并完成一次 GPIO18 识别，确认生成 WAV/JSON、珠颈斑鸠显示中文名和贴纸及“暂无合成音”，不替换成其他鸟；同时确认 `REC → TX → AI` 显示和扫描不中断。对照新证据判断 100ms 预热是否需要另行 A/B 调整，不在本任务直接修改。
