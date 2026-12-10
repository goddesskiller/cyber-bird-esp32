# 听声识鸟：宿主资源桥与 PBRD/1 协议

本文固定 MacBook 离线识别、资源缓存以及 USB / Wi-Fi 传输的当前契约。设备端录音、TF 事务和页面状态机已经接通；主机自测与整板联调结果分别记录，避免用其中一项替代另一项。

## 1. 职责与离线边界

- ESP32-S3 负责录音、显示、TF 缓存和 Lyrebird 合成音播放。
- MacBook 负责 BirdNET 推理、物种映射、贴纸下载转换和资料生成。
- BirdNET 推理不调用在线识别服务。首次准备模型、贴纸或资料时需要网络；已缓存的模型和资源可离线复用。
- 不下载完整贴纸仓库，只获取当前识别物种对应的资源。
- 找不到 Lyrebird 对应物种时，`speciesIndex=-1`，不得以其他鸟种代替。

## 2. 固定依赖与模型

主机环境使用 Python 3.14；依赖安装命令见 README。当前直接依赖为：

| 组件 | 固定版本 |
| --- | --- |
| `birdnet` Python 包 | `1.6.0` |
| BirdNET Analyzer 声学模型 | `2.4`，TF / FP32，LiteRT |
| `ai-edge-litert` | `2.4.1` |
| `onnxruntime` | `1.32.0` |
| `Pillow` | `11.3.0` |

BirdNET 包版本和分析器模型版本是两个不同编号，不能混用。

模型通过 `BIRDNET_APP_DATA` 指定到项目本地缓存，实际文件为：

```text
$BIRDNET_APP_DATA/acoustic-models/v2.4/tf/model-fp32.tflite
$BIRDNET_APP_DATA/acoustic-models/v2.4/tf/labels/en_us.txt
```

已下载文件的固定校验值：

| 文件 | 字节数 | SHA256 |
| --- | ---: | --- |
| `model-fp32.tflite` | 51726412 | `55f3e4055b1a13bfa9a2452731d0d34f6a02d6b775a334362665892794165e4c` |
| `labels/en_us.txt` | 259740 | `b50b77b7c3dfe40cd637e8cccdca0173a0a4ddee8867b830ff3c1a566f477f16` |

`recognize_pcm()` 使用 `birdnet.load("acoustic", "2.4", "tf", library="litert")`，`apply_sigmoid=True`、`sigmoid_sensitivity=1.0` 为推理默认值。每次输入取 top-5，排除非鸟类并优先选择有合成音或贴纸及中文资料完整的最高置信度鸟种；宿主桥返回该结果及其 sigmoid 置信度，应用层以 `0.60` 作为统一接受阈值。`--cache` 也只在大于等于该阈值时生成资源。

## 3. 音频输入

每个识别窗口严格为：

```text
48000 Hz × 3 秒 × 16-bit × 单声道 = 288000 字节
```

`recognize_pcm()` 拒绝其他字节数。WAV 自测输入要求 48 kHz、16-bit；立体声 WAV 只取左声道，交给推理的数据仍是 288000 字节单声道 PCM。设备 DMA 原始槽位数据不在这个主机接口直接传递，必须先由设备抽取成上述格式。

真实自测使用 BirdNET 官方 `soundscape.wav` 的前 3 秒，结果可复现为：

```json
{
  "scientific_name": "Poecile atricapillus",
  "english_name": "Black-capped Chickadee",
  "confidence": 0.8140558004379272,
  "species_index": 1,
  "map_version": "866c3d3012dc83f8322d26ae5b60df703be6c61af36744fe3564f42b536b98c3"
}
```

这是主机离线推理自测的固定参考值，不代表所有实录音频都能达到同一准确率。ES7210 实录音质和端到端结果另见 `docs/birdnet-validation.md`。

## 4. PBRD/1 帧

所有多字节整数均为小端序。头部由 Python `struct.Struct("<4sBBHIHHI")` 定义，固定 20 字节：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `magic` | 4 字节 | 固定 `PBRD` |
| `version` | `uint8` | 固定 `1` |
| `type` | `uint8` | 消息类型 |
| `flags` | `uint16` | 消息标志 |
| `transaction` | `uint32` | 一次录音、文件或查询事务 |
| `sequence` | `uint16` | 事务内块序号 |
| `reserved` | `uint16` | 保留，发送为 0 |
| `payloadLength` | `uint32` | payload 字节数，设备当前最大 8192 |

头部之后依次为 `payload[payloadLength]` 和 `crc32:uint32`。CRC 覆盖从 `magic` 到 payload 末尾，使用 CRC-32/ISO-HDLC（zlib 参数）。

其他边界：

- 路径不超过 128 字节，文本结果不超过 2048 字节。
- 设备单帧上限为 8192 字节，实机桥接 `PERCH_FILE_CHUNK=8192`；256/2048/4096 字节块仍可兼容，协议版本不因此改变。
- 设备在 `Serial.begin()` 前把 HWCDC RX 缓冲设为 4096 字节；默认 256 字节会截断文件帧。
- 设备给完整 payload 和末尾 CRC 的异常分片读取预算均为 5000 ms，空闲轮询仍为 2 ms；`readExact()` 每次批量读取当前已有字节，不再逐字节调用 Wi-Fi API。
- 错误 magic、版本、长度或 CRC 必须丢弃并重新同步，不得按未校验长度分配内存。
- 普通调试文本只能放入 `LOG` 帧，不能混入二进制流。

消息编号和方向：

| 值 | 名称 | 方向 |
| ---: | --- | --- |
| 1 | `REC_START` | 设备 → 宿主 |
| 2 | `REC_DATA` | 设备 → 宿主 |
| 3 | `REC_END` | 设备 → 宿主 |
| 4 | `FILE_BEGIN` | 宿主 → 设备 |
| 5 | `FILE_DATA` | 宿主 → 设备 |
| 6 | `FILE_END` | 宿主 → 设备 |
| 7 | `CACHE_QUERY` | 宿主 → 设备 |
| 8 | `RESULT` | 宿主 → 设备 |
| 9 | `ACK` | 双向，按消息集合校验 |
| 10 | `NACK` | 双向，按消息集合校验 |
| 11 | `ABORT` | 双向，设备中止时由设备 → 宿主 |
| 12 | `LOG` | 双向，按消息集合校验 |
| 13 | `DETAIL_QUERY` | 宿主 → 设备，查询静态详情包 |
| 14 | `DETAIL_PROGRESS` | 宿主 → 设备，报告详情生成进度 |
| 15 | `CALL_QUERY` | 宿主 → 设备，查询当次录音包 |
| 16 | `WORLD_QUERY` | 宿主 → 设备，校验共享世界底图 |
| 17 | `MEDIA_QUERY` | 宿主 → 设备，按 kind + CRC 校验共享媒体（兼容接口） |

`ACK/NACK` payload 固定为 `struct.Struct("<BHIB")`：

```text
originalType:uint8
sequence:uint16
offset:uint32
error:uint8
```

`REC_END` 是独立的零 PCM 结束帧并携带整段 CRC；最后一个 `REC_DATA` 不兼任结束帧。`RESULT` 的契约包含有符号 `speciesIndex:int32`、`confidence:float32`、`mapVersion`、缓存状态和可选路径。无合成音、无贴纸和无补充资料必须分别表示。

录音 PCM 采用停等重传：收到正确 ACK 才发送下一块。文件下载允许 1–4 包小批量，只有设置 `ACK_REQUIRED` 的批末/尾包需要等待累计 ACK；重复块不得重复追加，乱序块以 NACK 返回当前期望序号和已确认偏移。`FILE_DATA` 的 ACK 序号必须是刚接收的批末块序号，而不是下一块的期望序号。`CACHE_QUERY` 命中时，ACK 偏移可以是 0 或贴纸大小 `100352`，未命中错误码沿用 `CacheStatus`。

USB / Wi-Fi 断开、GPIO18 中止、宿主退出、超时和重连都必须结束旧事务，不能续写到新事务。宿主收到 `ABORT` 后清空旧 PCM 并继续监听，不直接退出进程。UDP 不采用定时关闭 socket 的保活方式：同一 socket 每 5 秒发送 `host-online`，只有真实读写错误才重连，避免闲置后本地端口变化导致首块 PCM 发往旧地址；发送遇到瞬时错误（包括 Errno 49）时先关闭旧 socket，再重建一次并重发，不能让保活异常终止桥接。重连递增 generation 并丢弃旧协议残帧。

### 4.1 窗口、超时与错误状态

- 每次 GPIO18 新尝试只录制一个窗口。录音不足 3 秒时显示 `SHORT REC`；BirdNET 置信度低于 0.60 时显示 `LOW CONF`。两者都在主循环中非阻塞显示 3 秒后自动返回 `STBY`，不自动重录；新识别和退出会清除旧倒计时。其他错误不套用自动恢复。
- PCM 每块 ACK 超时为 1.5 秒；结果与资源传输总等待上限为 120 秒。文件传输期间保持接收，不因固定的 30 秒默认值提前中止。
- `cacheStatus=0` 表示缓存命中或文件已提交，`3` 表示资源下载/生成失败，`4` 表示设备 TF 读写失败（协议 `error=4`）。
- 对已达到 0.60 阈值的识别结果，如有合成音可直接播放，无合成音显示“暂无该鸟合成音”，不能播放其他鸟；低于 0.60 的结果在 `acceptResult()` 前段拦截，不进入旧详情或生成塔台内容。
- 结果页 GPIO18 只返回雷达；识别中 GPIO18 中止当前事务并从第 1 窗口重新录音。

## 5. 物种映射

`assets/species-map.json` 由当前 `include/bird_data.h` 生成，包含 2423 个 0 基索引、来源提交和 SHA256。`mapVersion` 与映射 SHA256 相同：

```text
866c3d3012dc83f8322d26ae5b60df703be6c61af36744fe3564f42b536b98c3
```

规范化只处理大小写、下划线和空白；不自动处理 split/lump 或异名。固定回归项为 `Zosterops simplex → 114`（暗绿绣眼鸟）。`RESULT` 和 `meta.txt` 必须带同一 `mapVersion`，防止旧缓存把索引映射到错误鸟种。

## 6. 身份缓存格式

设备身份缓存只接受以下固定路径，安全学名由非 `[A-Za-z0-9_.-]` 字符替换为 `_` 得到：

```text
/birds/<Scientific_Name>/sticker.rgb565
/birds/<Scientific_Name>/meta.txt
```

贴纸严格为 224×224、RGB565、小端序，`100352` 字节。图片采用 Lanczos 等比缩放，透明区域按标题栏 `RGB(16,62,82)` 合成，避免黑底遮挡标题背景。

`meta.txt` 每行一个 UTF-8 `key=value`，当前契约 `formatVersion=3`，保存 `mapVersion`、`speciesIndex`、`stickerCrc`、中文名、学名、命名者、命名年份及必要的技术/许可字段。真实数据源只有命名年份，没有精确发现月日，不得虚构。未知 Lyrebird 映射时 `speciesIndex=-1`。

缓存写入必须先写贴纸并重新读取校验 CRC，最后提交带该 CRC 的 meta。读取时同时验证格式版本、映射版本和配对 CRC，v2 黑底缓存自动失效并重新生成，不能混用新旧贴纸与资料。`CACHE_QUERY` 命中后跳过重复传输。

实时 LIVE_DETAIL 的 map/profile/narration 不写入 TF；V1.2 静态包是另一条兼容路径，不能用旧动态缓存命中规则解释当前实时生成。

## 7. 资料快照与许可

贴纸和物种数据固定到 `alchaincyf/huashu-bird-sticker` 提交：

```text
fb4463b12e2d93c7dfc4335a1fc92203fb9173df
```

读取该快照的 `data/stickers.json` 与 `data/species.json`，不使用浮动的 `main`。贴纸署名与资料署名分开保存。

已核对的 Bird Album 页面提供插图 CC BY 4.0 信息，并在页脚标明 eBird 经 GBIF、CC BY 4.0 及 AVONET 数据来源。只有页面同时出现 GBIF 来源和明确 CC BY 4.0 条款时，桥接器才写入月份、地区、记录截止日期和 `dataCredit`；否则这些字段降级为 `暂无资料`。`recordBasis` 始终保留“记录多不代表鸟更多”的含义。

暗绿绣眼鸟真实缓存回归结果：

```text
zh=暗绿绣眼鸟
scientific=Zosterops simplex
authority=Swinhoe, 1861
speciesIndex=114
length=约11厘米
mass=约11克
months=4月、10–12月记录最多（北半球）
places=中国、美国、新加坡记录较多
recordCutoff=2024-12-31
stickerCrc=73e91327
```

黑顶山雀真实贴纸为 100352 字节、CRC32 `74597af5`；其页面未提供体长，因此 `length=暂无资料`，体重为 `约11克`。

## 8. 主机验证

```bash
python3 tools/verify_species_map.py
python3 tools/verify_bird_names.py
.venv/bin/python tools/verify_birdnet_protocol.py
.venv/bin/python tools/verify_birdnet_bridge.py
```

真实模型自测（WAV 需先裁为一个 3 秒窗口）：

```bash
BIRDNET_APP_DATA="$PWD/.superpowers/birdnet-cache/models" \
  .venv/bin/python tools/birdnet_bridge.py \
  --self-test .superpowers/birdnet-cache/soundscape-3s.wav --cache
```

测试覆盖帧分片、垃圾恢复、CRC、重复/乱序块、BirdNET 1.6.0 结构化结果、未知物种、缺字段、中文/英文 Bird Album 页面、许可降级、RGB565 字节序、缓存命中/未命中、256–8192 字节文件块和 1–4 包 ACK 批次。实录音质、共享 I2S 时钟恢复、重试上限、结果页面和独奏/拒绝播放分支见 `docs/birdnet-validation.md`。

## 9. V1.2 程序化雷达与候鸟航班静态资源

V1.2 不再生成时间轴动画、当次录音 `call.wav`、96 桶波形、月度统计或视频帧流。资源分为鸟种静态包、共享世界底图和嵌入式按键音：

- 静态包：`sticker.rgb565`、PRTE `map.bin`、`profile.txt`、`narration.wav`、`package.txt`，不再包含 `monthly.bin`。
- 共享底图：`world.rgb565`，480×192 RGB565 小端，184320 字节。
- 雷达恢复原程序化动画，MP4/PVB 和 JPEG 解码库已删除。按键音为固件内置 `assets/media/click.pcm`，无需向 TF 卡上传视频或按键音。
- 新塔台配音为 22050 Hz、16-bit、单声道，最长 45 秒，较相同时长 stereo 数据减少 50%；设备播放时复制到左右声道，旧 stereo 包仍按原格式兼容。进入候鸟航班页自动播放一次，不启动合成鸟叫。

文件 kind 数值保持协议兼容：

| 值 | 名称 | 当前用途 |
| ---: | --- | --- |
| 12 | `CACHE_FILE_MONTHLY` / `FILE_MONTHLY` | 旧协议保留，V1.2 不生成、不上传、不校验 |
| 13 | `CACHE_FILE_PROFILE` / `FILE_PROFILE` | MiniCPM 全部资料、迁飞路线与动态塔台播报词 |
| 14 | `CACHE_FILE_SCAN_VIDEO` / `FILE_SCAN_VIDEO` | 旧协议保留，当前不使用 |
| 15 | `CACHE_FILE_INFER_VIDEO` / `FILE_INFER_VIDEO` | 旧协议保留，当前不使用 |
| 16 | `CACHE_FILE_CLICK_SOUND` / `FILE_CLICK_SOUND` | 按键音兼容接口，当前直接嵌入固件 |
| 17 | `CACHE_FILE_TOWER_TRANSITION` / `FILE_TOWER_TRANSITION` | 设备本地通用塔台提示音 `/media/tower.wav`，配方 `0000000000000003` |

详情 `FILE_BEGIN` 为 73 字节：`kind + scientificName[48] + size + crc + recipeVersion[16]`。V1.1 的 sticker/meta 仍为 57 字节。旧 kind 5/9/11 只保留协议兼容，不进入 V1.2 生成或播放路径。

查询契约：

| 值 | 名称 | Payload | 含义 |
| ---: | --- | --- | --- |
| 13 | `DETAIL_QUERY` | `scientific[48] + mapVersion[65] + recipeVersion[16]`，129 字节 | 查询 formatVersion=2 静态包 |
| 16 | `WORLD_QUERY` | `expectedCrc:uint32`，4 字节 | 校验共享底图 |
| 17 | `MEDIA_QUERY` | `kind:uint8 + expectedCrc:uint32`，5 字节 | 旧共享媒体兼容查询，当前准备流程不调用 |

`CALL_QUERY` 是旧版兼容接口，V1.2 宿主不调用。`recordingVersion` 不写入根 `detail.txt`。

### 9.1 数据格式

- 根 `detail.txt` 使用 `formatVersion=2`，记录结构版本、静态配方、地图版本、包路径与 CRC、航线节点数、配音帧数、MiniCPM 数据源和共享底图 CRC。只有静态包完整时才提交，且必须最后提交。
- `map.bin` 使用 PRTE 航线格式替代散点 PMAP。头部为 `<4sHHI`：`PRTE`、version=1、reserved=0、nodeCount；每个节点为 `<HHBBH`：x、y、radius、role、reserved。节点顺序就是航线顺序，总数 3–7。
- role：1=origin，2=stopover，3=tower，4=destination。每条航线恰好一个起点、一个杭州塔台和一个终点，普通经停为 0–4 个。经纬度投影到 1000×400，再缩放到 480×192；只保存区域代表坐标，不保存精确观测位置。
- 完整路线固定为 `origin + stopovers[:towerIndex] + tower + stopovers[towerIndex:] + destination`。候鸟绘制连线和方向箭头，杭州使用独立高亮角色；留鸟不绘制迁飞箭头。始终使用全球底图，节点只显示符号和线，不绘制起点、杭州或终点的文字标签。
- V1.2 贴纸由原始 WebP 按 alpha 与标题栏 `RGB(16,62,82)` 合成；V1.1 仍使用黑底贴纸。详情文字、贴纸、地图和航线先写入 480×480 PSRAM 帧缓冲，完成后仅做一次整屏 blit，避免逐行刷新；分配失败时保留直接绘制回退。
- 页面采用三层机票式布局：上层为贴纸、中文名、迁飞时段、参考航程与“经停：杭州塔台”；中层为独立深色航线栏，暖黄色居中显示“繁殖地 → 越冬地”；下层为全球地图。保护状态仍保存在 profile，但页面不显示保护等级圆点或代码。路线文字中的月份 en dash 按完整 UTF-8 三字节分隔符解析，箭头使用加粗线条并与对应行垂直居中。
- `profile.txt` 使用 UTF-8 `key=value`，包含 `slogan/bodyText/status/diet/habitat/identification/threats/months/places/recordBasis/origin/destination/tower/towerIndex/migrationWindow/distanceText/seasonalStatus/movement/narration`。`status` 只能是 `CR/EN/VU/NT/LC/DD/NE`，`movement` 只能是 `migrant/resident`。
- `recordBasis=AI参考，非观测轨迹；路线点为区域代表坐标`。`recordCount` 只表示航线节点数，不是观测记录数。不得写入 occurrence、eventDate、datasetKey、recordLicenses、taxonKey 或其他 GBIF 查询/许可字段。
- `narration` 必须由 MiniCPM 根据当前鸟种和日期动态生成，为 8–160 字的塔台对航班直接通报，以具体鸟名作为呼号，逐字包含中文鸟名、“杭州”、“塔台”、“联络建立”和“请报告”。结构为“呼号与杭州塔台 → 联络建立 → 参考航线与杭州经停 → 请报告当前区域与飞行状态，保持频道畅通”，不得写成科普介绍；拒绝跑道、真实起飞/降落/起降指令、Mayday、紧急或撤离内容，描述性“典型起降地”不属于航空指令。
- 按键音为嵌入式 22050 Hz、16-bit、立体声 PCM。触摸初始化、轮询和触摸播放动作均停用，GPIO18 保留。

### 9.2 MiniCPM 与 VoxCPM2 数据边界

MiniCPM5-15B-A2.5B 一次生成 `{profile, route, tower, narration}`，不再调用 GBIF。`route` 包含 `origin/destination/stopovers/towerIndex/migrationWindow/distanceText/seasonalStatus/movement`；`tower` 是杭州联络经停，粗坐标由 MiniCPM 生成。保护等级、路线角色、月份范围、坐标有限性、节点数量和播报内容都经宿主校验，非法结果不得写入半成品。结构校验失败时只重试一次同一综合请求，不逐字段调用。

兼容规则保持严格：`towerCity=杭州` 会归一化到现有 tower 结构；保护等级接受标准代码及“易危”“VU（易危）”等等价写法并归一化；描述性“典型起降地”允许，但跑道、真实起飞/降落指令、Mayday、紧急和撤离仍拒绝，包括以“不涉及……指令”的否定形式出现时。

所有内容均为 AI 参考知识，不是当前这只鸟的观测轨迹。杭州只作为典型路线中的塔台联络经停，不生成实际起飞时刻、精确 ETA、航班号或未经支持的航空指令。`structureVersion=migration-tower-1`、`generatorVersion=10`，旧 `map-tower-1`、普通克隆、加速语音和 GBIF 配方不能命中。`generatedAt` 仅保留为元数据，不参与配方版本哈希，避免跨天或重启使有效缓存失效。

VoxCPM2 只把本次 MiniCPM 塔台文本转换为语音。按当前平台约定，`ref_audio` 仅接受 WAV、最大 5 MiB；原始 `clone.mp3` 先离线转为完整时长、16000 Hz、单声道、16-bit WAV。`PERCH_VOICE_REFERENCE_TEXT` 指向与完整 WAV 逐字一致的文本，调用时同时传入 `ref_text` 进行极致克隆，文本 SHA-256 纳入配方。输入前缀固定为 `(专业、冷静的塔台管制员语气)`，使用模型默认语速，不发送加速指令。API Key 仅从 `MODELBEST_API_KEY` 读取，参考音和逐字稿路径均不写入清单或日志。当前流程不需要 Lyrebird 仓库或 `PERCH_LYREBIRD_DIR`。

### 9.3 宿主准备与提交顺序

`prepare_v12(recognition)` 按以下顺序工作：

1. 计算静态配方，先查 `DETAIL_QUERY` 和 `WORLD_QUERY`，不再查询视频。
2. 只有静态包缺失才调用一次 MiniCPM 生成全部参考资料、迁飞路线、杭州联络经停和塔台词，再调用一次 VoxCPM2 生成配音；完整缓存不重复调用外部服务。
3. 分别补传贴纸、PRTE 航线、profile、配音和包清单；共享底图缺失时单独补传，不传月度或视频。
4. 所有共享资源处理后，最后提交根 `detail.txt`。任何生成或传输失败都返回 `detailStatus=3`，设备回退 v1.1 结果页，不提交半包，也不播放旧塔台音频冒充本次结果。
5. `DETAIL_PROGRESS` payload 为 18 字节：`phase:uint8 + percent:uint8 + recipeVersion[16]`。准备状态刷新 20 分钟超时；普通识别仍使用 120 秒超时，成功和失败 RESULT 都必须消费。

### 9.4 设备状态与音频互斥

- 第一次 GPIO18 播放按键音并开始录音，第二次再次播放按键音并进入上传/识别；第二次按键音结束后才采集板载麦克风窗口。雷达始终使用程序化动画，主循环保留 `delay(1)`。实时路径只显示 `BirdNET`、`MiniCPM5`、`VoxCPM2`，不插入 `CACHE`、`WAV UDP` 或 `DETAIL`。
- 待机与识别状态都执行 `linkPoll()`。当前 UDP 路径每个 datagram 读取一个完整 PBRD 帧，文件/语音活动期间每轮最多处理 4 帧；旧 TCP 兼容路径的 payload 和末尾 CRC 异常分片读取预算均为 5000 ms，2 ms 只用于空闲轮询。
- 识别成功进入候鸟航班页，渲染完成后自动播放一次本次塔台音频，结束后停留地图，不自动循环或启动合成鸟叫。
- 详情页 GPIO18 按下立即调用 `clickSoundPlay()`；短按在 `clickSoundBusy()==false` 后调用 `detailPlayerPlayNarration()`，避免按键音被塔台语音截断。播放中不重复启动，结束后可重播，不切页；长按至少 1000 ms 返回雷达并静音。
- 启动新流前必须确认旧 reader 已停止，stop-timeout 不得关闭仍读取的文件。已缓存页面在宿主断开后继续运行。
- 播放总线通过 `s_playbackNeedsRestore` 区分状态：初始化成功或已恢复为 22050 Hz 时直接复用，不再每次启动都禁用/重配/启用 I2S；只有 `audioConfigureMicrophone()` 改变共享时钟后才走 `reconfigurePlaybackBus()` 恢复。恢复失败保留待恢复标记，允许下次重试。所有 I2S 写入以 250 ms 为上限，禁止无限等待拖住主循环；日志使用 `audio: playback restore ready/reconfigure` 区分两条路径。恢复阶段的 begin/codec/bus/silence/done 诊断只走串口，不在每次按钮音启动时连续发送 5 个 UDP 包；输出启用失败日志保留 ready/idle/TX/restore/I2S 状态。
- ES8311 只在 `PA_CTRL` 已保持低电平的初始化阶段解除静音。运行期启停、恢复和故障路径不再反复访问 codec 的 I2C 静音寄存器，而是以静音 PCM 和 `PA_CTRL` 硬件开关控制输出，避免 Arduino I2C 锁的 `portMAX_DELAY` 进入按键和音频任务路径。
- 正常 `audioEnterSafeSilence()` 不调用 `s_i2s.end()`，也不清除 `s_ready`；它只停止渲染和流状态、等待写任务空闲、填充静音并关闭功放，避免每次恢复都重新初始化播放总线。只有真正的恢复/写错误路径才按既有故障处理。音频启动或停止超过 20 ms 时，通过 `linkLog` 记录阶段和耗时，便于区分按键音延迟与网络等待。
- `audioStreamStart()` 的默认效果为 `AudioStreamEffect::NONE`，仅 `transitionAudioPlay()` 和 `startNarration()` 显式传入 `AudioStreamEffect::RADIO`。无线电效果在 22050 Hz PCM 上使用约 300 Hz 高通、两级约 3400 Hz 低通、轻压缩、弱底噪和起止咔哒声，每次流启动重置状态；自然 EOF 才有结束咔哒声，错误停止不补播。按键音与鸟类合成音保持原始路径。
- DJI 模式的 `PERCH_AVFOUNDATION_DEVICE` 默认值为 `:Wireless Mic Rx`；`PERCH_AUDIO_INPUT=mac` 使用 MacBook 内置麦克风，默认值为 `:MacBook Pro麦克风`。两种模式都按名称只打开音频输入，避免误选手机相机或依赖动态设备序号。外部模式通过周期 `LOG` 帧 `host-audio-external` 声明音频来源，普通模式发送 `host-online`；设备在第二次按键音结束后据此跳过板载录音和 PCM 上传，直接进入 INFERRING，避免宿主识别期间的上传 ACK 超时。宿主 Wi-Fi 默认使用直连；MiniCPM/VoxCPM2 由 `_DIRECT_OPENER` 显式禁用代理，不受系统 HTTP/HTTPS/ALL_PROXY 配置影响。公共贴纸、物种索引和 Bird Album 下载使用 urllib 默认网络配置，可以继承系统代理；启动桥接时不得再统一清除这些变量，否则新鸟种资源会被迫直连并在部分网络上出现 TLS `Connection reset by peer`。

### 9.5 雷达状态、通用提示音与验证结果复用

- 不再进入黑屏连线页，也不在宿主启动时生成或上传固定话术。设备只从本地 `/media/tower.wav` 预载通用塔台 PCM；文件缺失只记录错误，不阻塞 BirdNET。通用提示音为 22050 Hz、16-bit、立体声，固定文本“候鸟航班，杭州塔台正在与你建立联络，请保持收听。”版本号为 `0000000000000003`。
- 首个 `DETAIL_PROGRESS` 到达后，雷达保持可见并启动一次通用提示音，后续 MiniCPM5/VoxCPM2、传输和缓存加载与其并行。加载完成时提示音仍播放则进入等待状态，自然结束后才启动正式 narration；失败、退出或开始新识别时停止并清理，禁止重复播放或与 narration 重叠。
- 右上角阶段文字直接切换，不使用呼吸效果，也不重复绘制固定副标题：待机 `STBY`、录音 `REC`，实时路径随后只显示 `BirdNET`、`MiniCPM5`、`VoxCPM2`。`prepare_live()` 不发送 phase0；phase5/percent=50 仅供旧 V1.2 static+world 缓存路径使用，实时路径不发送 phase5/percent=100。phase2/percent=65 表示首个 LIVE PCM 块已下发，不是整 WAV 下载。`N/E/S/W` 与 `TGT/SIG` 只在初始化或 reset 时绘制，避免方位字及其背景逐帧闪烁。
- `cacheLookup` 以 scientificName+mapVersion 为 key，`cacheLookupDetail` 以 scientificName+mapVersion+recipeVersion 为 key，`cacheLookupWorld` 以 expectedCrc 为 key。首次仍执行完整验证，精确命中才可提前返回；任何 `cacheWriterBegin` 先清空全部 memo，确保新写入后的第一次查询重新验证。`generatedAt` 不参与 `v12_recipe_version()` 哈希，真实格式、模型或结构变化仍须显式换版本。
- AI 的 `TGT=01` 与 `SIG=75%` 是等待识别的界面状态，不是模型结果。雷达只显示扫描线、网格和仪表，不叠加四角框、圆环、十字或其他目标标记；无需随机坐标、目标闪烁或扫过增亮效果。`lockX/lockY` 仅保留为兼容的状态字段，不参与绘制。REC/STBY/结果状态同样没有额外目标标记。

### 9.6 可靠 UDP 与流式音频

- 当前实机使用 `PERCH_TRANSPORT=udp`、`perch.local:8765`（或开发板实际 IP）。旧 `wifi`（TCP）和 `serial` 仅保留兼容，不作为本版验收路径。每个 UDP datagram 恰好承载一个完整 PBRD 帧（20 字节头、payload、4 字节 CRC），禁止把帧头、payload 和 CRC 分开发送。
- `PERCH_UDP_CHUNK` 默认 1200 字节，双向设备录音、文件和 LIVE_AUDIO 都遵守这一 MTU 安全值；协议帧上限仍为 `LINK_MAX_PAYLOAD=8192`，但不把大包当成分片优化目标。每批最多 4 帧，`ACK_REQUIRED` 只标在批末/尾批。普通 ACK 超时 1 秒，当前批最多重试 3 次；NACK 和超时都重发当前批，重试耗尽必须报错，不能输出 complete。
- `RESULT` 在设备成功解析后也发送 ACK；重复 RESULT、FILE_END 只重复确认，不重复打开详情或提交文件。DATA 重复序号只 ACK、不重复写入；乱序返回当前期望序号和已确认 offset。UDP 主机事务号从随机非零值开始，避免桥接重启后把新 RESULT 误判为旧重传。
- 外部麦克风的 `app: manual record begin/end/cancel` 不是普通日志，而是设备控制事务：设备通过 `linkManualCapture()` 发送带 `ACK_REQUIRED` 的 LOG，宿主先回 ACK 再执行命令；每个事务等待 200 ms，最多尝试三次，期间继续刷新雷达。同一 `(transaction, message)` 重试只执行一次，不能因 ACK 丢失重新启动 ffmpeg。若宿主确实缺少 begin，结束命令必须明确返回 `Capture error`，不能静默等待 120 秒。
- `LIVE_AUDIO_BEGIN` 单独允许 6 秒 ACK 上限，覆盖详情首次渲染耗时，避免实时页面已打开却被误判失败并回退 V1.1。该值是上限而非固定等待。
- 设备使用 `WiFiUDP` 和一次性 PSRAM `LINK_MAX_PAYLOAD+24` 缓冲，回复最近有效发送方 IP/port；`WiFi.setSleep(false)` 保留。主机 UDP 上线后发送 `host-online` LOG，供设备在首次主动上传录音前学习回复地址。UDP 读超时 20 ms、写超时 1 秒，空闲重连递增 generation 并丢弃旧协议状态。
- `FILE_DATA.flags` 的 bit0 为 `ACK_REQUIRED`，ACK 序号是刚接收的批末块序号，offset 是该批累计字节数。`send_file()` 仅在最后 ACK 成功后输出 `file complete`。
- 2026-12-06 同一 162332 字节 mono WAV（CRC32 `8604c692`）连续四次实传均完整通过 CRC/END，耗时依次为 2.807、2.562、2.638、2.548 秒。早期冷态和 8192 分包失败不计为成功；改为 1200 后，真实 VoxCPM2 首块 1.058 秒下发，472752 字节整流在 4.654 秒内完成 END CRC。

### 9.7 LIVE_DETAIL 与 VoxCPM2 流式播放

消息编号在旧协议后追加：

| 值 | 名称 | Payload 与含义 |
| ---: | --- | --- |
| 18 | `LIVE_DETAIL` | 32 字节固定头 + PRTE 航线 + UTF-8 profile |
| 19 | `LIVE_AUDIO_BEGIN` | 24 字节：session[16] + sampleRate:u32 + channels:u8 + bits:u8 + reserved:u16 |
| 20 | `LIVE_AUDIO_DATA` | 本次 session 的 22050 Hz、16-bit mono PCM 分块 |
| 21 | `LIVE_AUDIO_END` | `size:u32 + frames:u32 + crc:u32`，12 字节 |

`LIVE_DETAIL` 固定头依次为 `session[16]`、`recordCount:u32`、`mapSize:u16`、`profileSize:u16`、`sampleRate:u32`、`channels:u8`、`bits:u8`、`reserved:u16`。`recordCount` 为 3–7 个航线节点，不是观测条数；sampleRate 当前为 22050，channels=1，bits=16，reserved=0。

- 每次识别生成新的 sessionNonce、仿真进近数据和塔台文案，MiniCPM5/VoxCPM2 不因同鸟种命中旧动态详情。`origin` 必须是典型繁殖地，`destination` 必须是具体典型越冬地；杭州阳台只承担经停引导，不得替换端点。大杜鹃使用西伯利亚至印度及东南亚，不使用“北方繁殖地”“南方越冬地”等泛称。苍头燕雀使用“西西伯利亚 → 新疆天山 → 内蒙古 → 河北 → 杭州阳台 → 湖南”的中国段参考路线，境外繁殖端不得硬改为中国；其他有中国迁徙或越冬记录的鸟种也应包含合理中国经停区域，无中国记录时不得虚构。
- `distanceText` 根据原始路线坐标计算，不包含杭州阳台绕行里程；`departureDate` 明确包含“仿真”标记，不是实测起飞日期。 profile 必须含 `origin/destination/tower/migrationWindow/departureDate/distanceText/seasonalStatus/movement/narration`。
- 动态 map/profile 保留在 PSRAM，LIVE 音频也只保留当次 PSRAM buffer，不写动态 TF 包。设备累计 44100 字节后首播；END 前允许边收边播，播放追上写入时补静音，END 校验 size/frames/CRC 后才允许当次重播。下一次识别清空 session，短按重播不再调用模型。
- 身份缓存 `meta.txt` 使用 `formatVersion=3`，只保存中文名、贴纸、命名者和命名年份及必要技术/许可字段；没有精确发现月日，不能伪造。贴纸透明区按标题栏 `RGB(16,62,82)` 进行 alpha 合成，v2 黑底缓存自动失效并重新生成。共享世界底图嵌入固件，184320 字节，SHA256 `3e6220113df23219e26f94def17a0d5393558c52fbd985faf0135acf2a9861bd`，CRC32 `f300e9b3`。
- 播放恢复复用原 I2S/DMA 通道，只重配 22050 Hz 时钟、槽位和引脚，不再 `end()` 后重新申请 DMA，避免详情渲染后的内部 RAM 碎片导致播放器失败。第二次按键音自然结束后才进入麦克风采集。
- `cacheLookup` 与 `cacheLookupDetail` 的 memo 键先通过 `scientificPathName` 规范化，因此主机查询的 `Cuculus_canorus` 和详情页的 `Cuculus canorus` 共用同一已验证身份缓存；writer begin 仍清空全部 memo，未删除任何实际文件校验。

### 9.8 实时详情分片绘制与字体复用

- 仅 LIVE_DETAIL 首帧采用协作式分片；公共 103 字形在待机逐字预热，固定 480×40 脚注在待机一次性绘制到 PSRAM，可见文字在 440–479 区域内垂直居中。标题按背景/贴纸、鸟名、起飞、航程、经停、起点、终点分片；地图按世界图、路线节点、脚注、唯一一次全屏推送分片。完整帧就绪前保留雷达旧帧，不显示黑屏或半成品详情。推送的帧高为 462，推送后完整覆盖 480×40 脚注区域，防止上一页字形残留成底栏假下划线。起飞与迁徙路线的箭头使用独立线段绘制，分别位于 y=80、y=241。
- size=2/weight=700 的粗体字形使用最多 96 项的独立缓存，位图存 PSRAM，测量和绘制共用 advance/bitmap，缓存满或分配失败回退原 FreeType 路径。单条文字宽度缓存键包含文本、字号和字重；不得用不渲染的测量路径改变末字宽度。
- 2026-12-07 实机首帧资源读取 206 ms，分片绘制 1187 ms，maxSlice 164 ms；起飞 72 ms、航程 82 ms、经停 69 ms、起点及路线测量 164 ms，其余单片低于 50 ms 慢片日志阈值。实机状态日志只有 `BirdNET → MiniCPM5 → VoxCPM2`，没有额外 CACHE/DETAIL 切换。
- VoxCPM2 首块在流开始后 1.254 s 下发，整流 472752 字节在 2.889 s 完成，首播日志位于两者之间；当次重播另见 `detail: live replay start`，不调用模型。

### 9.9 Mac 全量照片与身份资料预缓存

- `tools/precache_birds.py` 按 `huashu-bird-sticker` 的 11011 个完整物种/贴纸条目准备资源，复用 `make_cache()` 的别名、许可、Bird Album 和 RGB565 转换，不克隆完整贴纸仓库，不调用模型，也不直接写 TF。Lyrebird 的 2423 种只限制合成音，不限制 BirdNET 识别或详情资源。
- 中文名以该库 `names.zh-Hans` 优先，缺失才回退本地名或英文名；旧缓存的中文名不一致时重新生成。
- 默认 4 个并发工作者，允许 1–8。已有缓存必须通过 100352 字节、CRC 和身份字段校验才复用；损坏缓存重新生成。单项失败不终止整批，失败写入 `precache-report.json`，重复执行可续跑。
- 公共下载沿用系统网络配置，MiniCPM/VoxCPM2 仍由 `_DIRECT_OPENER` 直连。可用 `--source /path/to/huashu-bird-sticker` 改为本地只读处理：索引和 WebP 都直接读取，不再逐张联网；本地索引 SHA256 以 `local-<sha256>` 记录来源，不冒充固定在线版本。预缓存期间暂停桥接，避免共享文件并发写入；只有报告 `failed=[]` 才算全量完成。
- 后续识别仍按需把当前鸟种的静态图片写入 TF；任何 FILE_STICKER/META 或详情写入都先检查并创建 `/birds` 与 `/birds/<scientific>`，首次遇到新鸟种时不能依赖详情目录已经存在。MiniCPM 文案和 VoxCPM 语音不批量缓存，继续逐次实时生成。

### 9.10 VoxCPM2 文案的本地留存

- 每次 `prepare_live()` 成功生成 MiniCPM 文案后、发送 `LIVE_DETAIL` 前，把实际送入 VoxCPM2 的原文保存到 MacBook。默认目录为 `.superpowers/birdnet-cache/narrations/`，可用 `PERCH_NARRATION_DIR` 覆盖；不写 TF，不覆盖旧文件。
- 每次识别一个 UTF-8 `.txt`，文件名包含本地时间、session 前 8 位和安全学名。正文含生成时间、鸟名、BirdNET 置信度、完整 session、阳台跑道、高度、距离、地速、风向风速，以及完整塔台文案。
- 保存失败按资源错误处理，不静默漏存。重启桥接不会删除已有文本。该目录是运行产物，不提交到 git。

### 9.10 跑道变化与识别耗时统计

- `make_landing_approach(previous_runway)` 支持 01–04 号阳台跑道，并排除上一次跑道；`_live_recipe()` 将本次跑道记为下一次的排除项，因此同一桥接进程内相邻识别不重复。高度 30–180 米、距离 0.4–2.5 公里、地速 18–32 节、八种风向及 1–6 m/s 风速继续按安全随机源生成。
- `SessionTiming` 只在 Mac 内存中记录单调时钟，不在音频包之间写磁盘。每次成功首播且整流完成，或失败/低置信度结束时，向 `timings.jsonl` 和 `timings.csv` 各追加一行；同一场次不会重复写入。
- 默认目录与字幕相同：`.superpowers/birdnet-cache/narrations/`，可用 `PERCH_NARRATION_DIR` 覆盖。CSV 字段包含 BirdNET、身份缓存、MiniCPM、LIVE_DETAIL、Vox 首块、Vox 到首播、Vox 整流、识别到首播、总会话耗时、设备绘制耗时和跑道。`recognition_to_playback_ms` 包含生成与等待开销，不要求等于各段简单相加。
- 记录使用 Mac 收到设备日志的时间，不声称与 ESP32 内部时钟进行了同步。失败和低置信度使用独立 outcome，不能用它们伪造成功首播耗时。无需修改 ESP32 固件，也不增加 UDP 消息。
