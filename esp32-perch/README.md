# PERCH v1.2｜候鸟雷达与阳台塔台

PERCH 是一个基于 **ESP32-S3 + 2.16 英寸 AMOLED** 的鸟类互动项目。v1.2 将鸟声识别、候鸟迁徙资料和航空塔台角色扮演组合在一起：设备听取鸟叫，BirdNET 给出可能鸟种，MiniCPM 生成参考航线与塔台文案，VoxCPM2 合成语音，最后由 ESP32 展示“候鸟航班”并流式播放播报。

> 这里的“雷达”和“降落”是交互设计，不是雷达波探测或真实航空指挥。路线为 AI 参考，跑道、高度、距离、地速和风向风速均为仿真数据，不是对真实鸟只的定位或轨迹观测。

## 实机效果图

![PERCH v1.2 候鸟航班详情页：苍头燕雀、迁飞时段、参考航程与杭州塔台经停](docs/assets/perch-v1.2-detail.jpg)

## Demo 视频

[![PERCH v1.2 实机演示 GIF](docs/demo-v1.2.gif)](docs/demo-v1.2.mp4)

**[点击动画观看完整 V1.2 Demo（4K，约 28.6 秒，含声音）](docs/demo-v1.2.mp4)**。GIF 仅用于静音预览，完整流程包含按键录音、BirdNET 识别、候鸟航班详情与 VoxCPM2 塔台播报。

视频讲解账号：[B 站](https://space.bilibili.com/492428186) · [YouTube](https://www.youtube.com/@emw_studio) · [X](https://x.com/emwstudio)

## v1.2 功能

- **程序化雷达**：荧光扫描、方位刻度和 `STBY → REC → BirdNET → MiniCPM5 → VoxCPM2` 状态反馈。
- **听声识鸟**：在 Mac 上运行 BirdNET，按滑动窗口分析录音，输出候选鸟种和置信度。
- **动态候鸟航班**：MiniCPM5-15B-A2.5B 生成鸟类资料、典型迁徙区域、杭州阳台经停和当次塔台文案。
- **三层详情页**：中文鸟名与贴纸、迁飞时段与参考航程、繁殖地至越冬地航线、世界地图及“AI 参考，非观测轨迹”说明。
- **流式塔台播报**：VoxCPM2 使用授权参考音合成语音，通过带 ACK、重传和 CRC 校验的 UDP 桥接发送到 ESP32，边生成、边传输、边播放。
- **当次重播**：详情页短按重播本次语音，不再次调用模型；长按约 1 秒返回雷达。
- **中文与贴纸缓存**：TF 卡保存鸟种身份资料和贴纸；每次识别仍重新生成动态路线、进近数据、文案和语音。
- **完整记录**：Mac 保存实际播报文案、识别诊断和各阶段耗时，便于复核与制作字幕。

### 数据规模说明

本地预缓存覆盖 **huashu-bird-sticker 的 11011 个鸟种贴纸与中文资料**。这个数字是资料库规模，**不等于 BirdNET 可识别 11011 种，也不代表识别准确率承诺**。BirdNET 的可识别范围取决于其模型与标签。

## 工作流程

```text
GPIO18 按键
   ↓
MacBook 麦克风 / DJI Mic / 板载 ES7210 麦克风
   ↓
BirdNET（Mac 本地推理）
   ↓ 可能鸟种与置信度
MiniCPM5-15B-A2.5B
   ├─ 鸟类资料与典型迁徙区域
   ├─ 杭州阳台经停与仿真进近
   └─ 当次塔台文案
   ↓
VoxCPM2 语音合成
   ↓ UDP 流式音频 + ACK / 重传 / CRC
ESP32-S3：详情页显示与扬声器播放
```

鸟种贴纸与中文资料由 Mac 配对并写入 TF 缓存。动态航线、塔台文案和语音属于当次 session，不沿用旧识别的动态结果。

## 快速开始

### 1. 硬件与服务

- [Waveshare ESP32-S3-Touch-AMOLED-2.16](https://docs.waveshare.com/ESP32-S3-Touch-AMOLED-2.16)，480×480，ESP32-S3R8。
- TF 卡，用于中文字体、身份缓存和固定塔台提示音。
- 一台 macOS 电脑；当前实机流程在 MacBook 上验证。
- 开发板与电脑连接同一路由器，首次烧录使用 USB，之后可独立供电并通过 Wi-Fi 工作。
- ModelBest API Key，以及**已获授权**的音色参考 WAV 和对应逐字稿。

### 2. 获取源码

```bash
git clone https://github.com/emwstudio/esp32-perch.git
cd esp32-perch
```

当前主分支对应 v1.2。旧稳定版本可通过 `v1.1.0`、`v1.0.0` 标签获取。

### 3. 准备 Mac 环境

```bash
python3.14 -m venv .venv
.venv/bin/python -m pip install \
  'birdnet==1.6.0' 'ai-edge-litert==2.4.1' \
  'onnxruntime==1.32.0' 'Pillow==11.3.0' \
  'numpy' 'scipy' 'platformio==6.2.0' 'pyserial>=3.3' 'intelhex'
brew install ffmpeg
```

工具链使用 pioarduino `55.03.311`（Arduino-ESP32 3.3.11 / IDF 5.5.5）。首次运行 BirdNET 和准备新鸟种资料时需要网络。

### 4. 写入中文字体

将 TF 卡插入开发板，把 `platformio.ini` 中的 `LYREBIRD_FONT_UPLOAD` 设为 `1` 并烧录，然后运行：

```bash
.venv/bin/python tools/push_font.py --port /dev/cu.usbmodem3101
```

工具会写入并校验 `assets/fonts/NotoSansSC.ttf` 与 `OFL.txt`。看到两条 `verified` 后，将 `LYREBIRD_FONT_UPLOAD` 改回 `0`。此步骤通常只需一次。

### 5. 配置当前终端

```bash
export PERCH_WIFI_SSID='你的路由器名称'
export PERCH_WIFI_PASSWORD='你的路由器密码'
export MODELBEST_API_KEY='你的 ModelBest API Key'
export PERCH_VOICE_REFERENCE='/path/to/authorized-voice.wav'
export PERCH_VOICE_REFERENCE_TEXT='/path/to/authorized-voice.txt'
```

参考音必须是 WAV、最大 5 MiB；逐字稿为 UTF-8 文本。API Key、Wi-Fi 密码、参考音和逐字稿只放在本地环境或私有路径，**不要提交到仓库**。

### 6. 构建并烧录

```bash
PERCH_RELEASE_VERSION=v1.2.0 ./scripts/build-firmware.sh
.venv/bin/pio run -e waveshare-amoled-2-16 -t upload \
  --upload-port /dev/cu.usbmodem3101
```

发布构建脚本支持 `PERCH_RELEASE_VERSION`；不设置时仍使用 Git describe。仓库发布的合并镜像不应包含任何个人路由器凭据。

进入下载模式：按住 BOOT，重新插拔 USB 或重新上电，再松开 BOOT，选择 `USB JTAG/serial debug unit` 端口。

### 7. 启动 UDP 桥接

使用 MacBook 内置麦克风：

```bash
PERCH_AUDIO_INPUT=mac \
PERCH_TRANSPORT=udp \
PERCH_WIFI_HOST=perch.local \
PERCH_WIFI_PORT=8765 \
.venv/bin/python -u tools/birdnet_bridge.py \
  --listen --port /dev/cu.usbmodem3101
```

- `perch.local` 无法解析时，将 `PERCH_WIFI_HOST` 改为开发板实际 IP。
- UDP 模式不访问 `--port` 指定的 USB 串口，该参数仅为启动命令兼容保留。
- 使用板载麦克风时省略 `PERCH_AUDIO_INPUT` 或设为 `device`。
- 使用 DJI 时设为 `dji`；可用 `PERCH_AVFOUNDATION_DEVICE` 覆盖默认输入设备名称。
- 默认 UDP 分包 1200 字节，每批最多 4 帧，ACK 超时 1 秒并最多重试 3 次；不是无校验裸 UDP。

## 操作方式

| 操作 | 行为 |
| --- | --- |
| 雷达页第一次短按 `GPIO18` | 播放按键音并进入 `REC` |
| 第二次短按 | 停止录音并进入 BirdNET；少于 3 秒显示 `SHORT REC` |
| 录音达到 30 秒 | 自动停止并识别 |
| 置信度低于 0.60 | 显示 `LOW CONF`，约 3 秒后返回待机 |
| 识别成功 | 显示 `MiniCPM5 / VoxCPM2` 阶段，随后进入候鸟航班详情并自动播报一次 |
| 详情页短按 | 重播当次塔台语音，不重新调用模型 |
| 详情页长按约 1 秒 | 停止播放并返回雷达 |

每次新识别都会重新生成动态内容，并从 01–04 号阳台跑道中选择当次跑道，避免与上一场重复。所有进近数字均为仿真数据。

## 缓存与本地文件

### TF 卡

- `/NotoSansSC.ttf`、`/OFL.txt`：中文字体与许可。
- `/birds/<scientific>/`：中文名、贴纸、命名者与命名年份等身份资料。
- `/media/tower.wav`：可选的固定通用塔台过渡提示音；缺失时只记录日志，不阻塞 BirdNET，宿主不会在启动时自动生成或上传。

### Mac（默认均被 `.gitignore` 排除）

- `.superpowers/birdnet-cache/`：模型、物种索引、贴纸缓存和全量预缓存报告。
- `.superpowers/birdnet-cache/narrations/`：实际 VoxCPM2 文案及 `timings.jsonl` / `timings.csv`。
- `.superpowers/birdnet-diagnostics/`：原始录音与 BirdNET 候选诊断。

使用本地花叔贴纸仓库预缓存：

```bash
.venv/bin/python tools/precache_birds.py \
  --source /path/to/huashu-bird-sticker \
  --workers 4
```

工具支持断点复用、1–8 并发、CRC 与身份字段校验。Mac 全量缓存不代表 TF 已预先写入全部鸟种；TF 仍按实际识别到的鸟种首次写入。

## 构建与验证

```bash
for test_file in tools/verify_*.py; do
  .venv/bin/python "$test_file" || exit 1
done

PERCH_RELEASE_VERSION=v1.2.0 ./scripts/build-firmware.sh

cd web
npm install
npm run check
npm run build
```

验证覆盖合成器、中文字体与排版、雷达状态、详情布局、BirdNET 候选、UDP/TCP 传输、缓存提交、MiniCPM 结构校验、VoxCPM2 流式解码、无线电效果与耗时统计。

真实目标板已完成 BirdNET 识别、动态详情首播与当次重播；详细证据和未完成事项见 [验证记录](docs/birdnet-validation.md)，协议见 [BirdNET 与资源桥说明](docs/birdnet-protocol.md)。

## 已知限制

- BirdNET 在 **Mac** 本地运行，不是 ESP32 端离线识别；MiniCPM 与 VoxCPM2 需要联网及 ModelBest 服务。
- 鸟声识别可能受噪声、录音时长和素材质量影响，低置信度结果不会进入动态详情。
- AI 路线是粗粒度区域参考，可能出错；不得当作科研记录或某只鸟的真实迁徙轨迹。
- 每次实时生成都会产生等待时间；身份缓存命中不会跳过当次 MiniCPM/VoxCPM2。
- 长时间运行后曾偶发按键音启动延迟，虽然后续完整流程已恢复正常，仍保留为稳定性观察项，不能视为永久根治。
- 当前硬件适配仅面向 Waveshare ESP32-S3-Touch-AMOLED-2.16，不包含 M5Stack Fire、CoreS3 或 M5Unified。

## 系列版本

| 版本 | 主要功能 | 素材与发布 |
| --- | --- | --- |
| **v1.2** | 候鸟雷达、MiniCPM 动态航线、杭州阳台塔台、VoxCPM2 流式播报 | [效果图](docs/assets/perch-v1.2-detail.jpg) · [GIF 预览](docs/demo-v1.2.gif) · [Demo 视频](docs/demo-v1.2.mp4) |
| **v1.1** | BirdNET 听声识鸟、中文资料与贴纸、Lyrebird 合成音 | [效果图](docs/assets/perch-v1.1-radar.jpg) · [GIF](docs/demo-v1.1.gif) · [视频](docs/demo-v1.1.mp4) · [发布](https://github.com/emwstudio/esp32-perch/releases/tag/v1.1.0) |
| **v1.0** | 2423 种鸟叫物理建模合成、中文触摸界面、合唱与独奏 | [GIF](docs/demo.gif) · [视频](docs/demo.mp4) · [发布](https://github.com/emwstudio/esp32-perch/releases/tag/v1.0.0) |

## 目录结构

```text
assets/                 字体、许可、嵌入式按键音与世界底图
docs/                   版本素材、协议与验证记录
include/                应用、缓存、音频、网络与界面接口
src/                    ESP32 固件、雷达、详情页和硬件驱动
tools/                  BirdNET 桥接、模型客户端、资源工具与验证脚本
web/                    中文 Web Serial 烧录页
scripts/                固件构建与发布镜像打包
partitions.csv          应用分区
platformio.ini          目标板构建配置
```

主要模块：

- `src/app_birdnet.cpp`：按键、录音、识别和详情状态机。
- `src/radar_ui.cpp`：程序化雷达与阶段反馈。
- `src/detail_player.cpp`、`src/bird_detail_ui.cpp`：候鸟航班详情、首播与重播。
- `src/birdnet_link.cpp`、`tools/udp_serial.py`：PBRD 帧、UDP ACK、重传与 CRC。
- `tools/birdnet_bridge.py`：BirdNET、录音、缓存、模型调度与流式发送。
- `tools/modelbest_clients.py`：MiniCPM 资料/文案与 VoxCPM2 语音客户端。
- `tools/live_timing.py`：真实场次分阶段耗时记录。
- `src/audio_es8311.cpp`、`src/radio_effect.cpp`：PCM 输出与塔台无线电效果。

## 许可证与致谢

原项目：**[Lyrebird](https://github.com/sha5b/Lyrebird)**，作者 **Shahab Nedaei · variable.gallery**。硬件版本移植自 [sha5b/M5Stack-Lyrebird](https://github.com/sha5b/M5Stack-Lyrebird)。

本项目的移植和修改遵循原项目 **CC BY-NC-SA 4.0（非商业使用）**。第三方资源分别遵循各自条款：

- 鸟贴纸来自 [huashu-bird-sticker（花叔）](https://github.com/alchaincyf/huashu-bird-sticker)，按 **CC BY 4.0** 使用并保留署名。
- 原始分析录音来自 xeno-canto 和 iNaturalist，本仓库不分发这些录音。
- 中文鸟名与资料使用 IOC World Bird List、AviList、AVONET 等来源，各自遵循对应许可。
- 中文字体使用 Noto Sans SC，并附 OFL 许可证。
- 世界底图使用 Natural Earth 公共领域数据，详见 [地图资源与许可](assets/bird-maps/README.md)。
- BirdNET 模型、BirdNET Analyzer 及标签遵循各自上游条款。
- MiniCPM 与 VoxCPM2 通过 ModelBest API 使用；声音克隆参考音必须由调用方确认授权，本仓库不分发参考音。
- ES8311 驱动保留 Apache-2.0 声明；Arduino_GFX、SensorLib、XPowersLib 等保留各自许可证。
