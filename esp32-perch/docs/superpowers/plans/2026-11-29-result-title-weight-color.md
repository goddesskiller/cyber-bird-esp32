# 结果页标题字重与配色方案 A 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 中文鸟名使用白色 SemiBold 600，拉丁名与命名者使用两级青灰色，同时保持其余结果页布局不变。

**Architecture:** 在现有 Noto Sans SC 渲染器中增加受控字重切换。设备端 OpenFontRender 删除了 GX 可变字体源码，因此使用其自带的 `FT_GlyphSlot_Embolden` 完成标题加粗。既有 400 字形缓存只在当前字重为 400 时使用，其他字重直接采用当前 FreeType 字形和度量；标题绘制后立即恢复 400。

**Tech Stack:** ESP32-S3 Arduino/C++、FreeType、Python/C++ 回归验证、PlatformIO。

**Spec:** `docs/superpowers/specs/2026-11-29-birdnet-result-v1-layout-design.md`

## Global Constraints

- 中文名为 `#FFFFFF`、字重 600；拉丁名为 `#D0ECF0`；命名者为 `#B0D4DC`。
- 不修改布局、字号、贴纸、动画、底部置信度或其 4px 上移量。
- 黄色只保留标题分割线；不得重复描边模拟加粗。
- 400 缓存不得被其他字重误用，标题绘制后恢复 400。

## Review Focus

- 可变字体第一次以 600 绘制且 400 缓存尚未建立：先建立 400 缓存，再恢复调用方字重，由真实 FreeType 预览验证。
- 非 400 字重不得命中 400 缓存：由 `verify_chinese_text.py` 的真实粗体像素对比覆盖。
- 标题结束后拉丁名、命名者与底部仍使用 400：由 `verify_birdnet_ui.py` 的字重调用顺序覆盖。
- 长中文名省略逻辑使用同一 600 字重度量：由现有 `resultUiText()` 调用链和宽度回归共同覆盖。

---

### Task 1: 标题 SemiBold 与两级青灰信息色

**Files:**
- Modify: `include/chinese_text.h`
- Modify: `src/chinese_text.cpp`
- Modify: `src/result_ui.cpp`
- Test: `tools/verify_chinese_text.py`
- Test: `tools/verify_birdnet_ui.py`

**Interfaces:**
- Consumes: 现有 `FT_GlyphSlot_Embolden()`、`resultUiText()` 和真实字体预览。
- Produces: `bool chineseTextSetWeight(uint16_t weight)`；成功时切换当前字重并返回 true，失败时保留原字重并返回 false。

- [ ] **Step 1: 写入会失败的字重与颜色回归**

在 `verify_birdnet_ui.py` 记录 `chineseTextSetWeight()` 调用，断言标题使用 600 后恢复 400，并断言三行颜色分别为白色、`rgb565(208,236,240)`、`rgb565(176,212,220)`。在 `verify_chinese_text.py` 用 FreeType 原生 600 绘制真实预期标题，与 `resultUiDraw()` 的标题像素比较，防止只改颜色而未真正加粗。

- [ ] **Step 2: 运行测试并确认 RED**

Run: `.venv/bin/python tools/verify_birdnet_ui.py && .venv/bin/python tools/verify_chinese_text.py`
Expected: 当前 400 纯黄标题与预期不符；新增接口桩存在但生产代码尚未调用。

- [ ] **Step 3: 实现受控字重切换和方案 A 配色**

实现 `bool chineseTextSetWeight(uint16_t weight)`。400 缓存建立前保存并恢复调用方字重；`cachedGlyph()` 和 size-2 缓存度量只在 400 使用。`resultUiDraw()` 在标题 `resultUiText()` 前设置 600，返回后恢复 400，并应用三行指定颜色。

- [ ] **Step 4: 运行相关测试并确认 GREEN**

Run: `.venv/bin/python tools/verify_birdnet_ui.py && .venv/bin/python tools/verify_chinese_text.py`
Expected: 全部通过；真实标题像素与原生 FreeType 600 一致，信息色和恢复顺序正确。

- [ ] **Step 5: 完整验证并刷入实机**

Run: `for test in tools/verify_*.py; do .venv/bin/python "$test" || exit 1; done`
Run: `./scripts/build-firmware.sh && .venv/bin/pio run -e waveshare-amoled-2-16 -t upload --upload-port /dev/cu.usbmodem3101`
Expected: 全部通过且烧录校验成功。启动暗绿绣眼鸟演示，确认白色粗体标题和两级青灰信息色。
