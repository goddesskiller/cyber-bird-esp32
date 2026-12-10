# Wi-Fi 无线桥接 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用 ESP32 Wi-Fi 热点和 Mac TCP 客户端替代 USB 串口桥，保留全部识别和手动起停行为。

**Architecture:** 固件在 `birdnet_link` 内以 WiFiClient 封装读写；Mac 新增独立 `WifiSerial` 适配器，由 `PERCH_TRANSPORT=wifi` 选择。PBRD 帧和应用逻辑不变。

**Tech Stack:** Arduino WiFi/WiFiServer、Python socket/select、现有 PBRD。

**Spec:** `docs/superpowers/specs/2026-12-01-wifi-bridge-design.md`

## Global Constraints

- ESP32 使用 STA 加入现有路由器，地址 `perch.local:8765`；Mac 不切换网络。
- 路由器凭据通过 `PERCH_WIFI_SSID`、`PERCH_WIFI_PASSWORD` 在烧录时注入，不写入仓库。
- 默认仍保留原串口模式，只有 `PERCH_TRANSPORT=wifi` 才使用 TCP。
- 不修改 BirdNET、手动起停、缓存或 RESULT 协议。
- 连接中断自动重试，不提交 `.superpowers/`。

## Review Focus

- 路由器或开发板未就绪：宿主不得崩溃，必须重试。
- 连接中断：读写与重连必须分离，由 fake socket 测试覆盖。
- 帧一致性：只替换传输，不改变 PBRD，由现有链接回归覆盖。

---

### Task 1: Wi-Fi 传输与验证

**Files:**
- Create: `tools/wifi_serial.py`
- Create: `tools/verify_wifi_serial.py`
- Create: `tools/wifi_build_config.py`
- Create: `tools/verify_wifi_build_config.py`
- Modify: `platformio.ini`
- Modify: `src/birdnet_link.cpp`
- Modify: `tools/birdnet_bridge.py`
- Modify: `tools/verify_birdnet_link.py`
- Modify: `tools/verify_app_birdnet.py`
- Modify: `README.md`

**Interfaces:**
- Produces: `WifiSerial.read/write/in_waiting/reset_input_buffer`；固件 `linkAvailable/linkRead/linkWrite`；`PERCH_TRANSPORT=wifi`。

- [ ] **Step 1:** 为 WiFiSerial 连接、读写和重连写失败测试，并添加固件 STA、mDNS 与凭据注入检查。
- [ ] **Step 2:** 运行新测试和应用/链接检查，确认因缺少局域网实现失败。
- [ ] **Step 3:** 实现 WifiSerial、固件 WiFiClient、STA、mDNS 和宿主传输选择。
- [ ] **Step 4:** 运行全部 `tools/verify_*.py`，构建烧录并恢复 `web/static/firmware`。
- [ ] **Step 5:** Mac 保持原局域网，以 WiFi 模式启动桥接并完成一次手动识别。
