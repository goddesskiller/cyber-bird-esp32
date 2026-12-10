# v1.1 听声识鸟：实机验证记录

本文记录 Waveshare ESP32-S3-Touch-AMOLED-2.16 与 MacBook 资源桥的实际结果。纯主机 BirdNET 自测不计入实板验证。稳定版 v1.0.0 及其发布二进制未被修改。

## 1. 当前流程覆盖

当前 v1.1 使用手动起停、DJI 数字音频、Mac 离线 BirdNET、TF 配对缓存和 Lyrebird 合成音。完整软件回归同时覆盖 12724 个音节、2423 个中文鸟名、PBRD/1 编解码、TF 配对、长文本布局、中文字体、应用状态机和 Web Serial 生产构建。

已覆盖：

- 第一次 `IO18` 开始、第二次停止的手动 `REC → TX → AI → RESULT` 流程。
- 每 1.5 秒切一个 3 秒窗口并取最高分，不自动反复录音。
- 首次资源写入、重复缓存命中、结果页、独奏、无合成音降级和长文本。
- 普通路由器局域网中的 TCP 连接、读写、断线重试和重连。
- 低于 3 秒取消、超过 30 秒自动停止，以及识别中主动中止。

## 2. DJI 与大杜鹃实测

使用 DJI Mic Mini 接收器的 USB 数字音频输入 Mac，设置 `PERCH_AUDIO_INPUT=dji`。多段大杜鹃测试音均完成识别和合成音启动：

| 项目 | 实测结果 |
| --- | --- |
| 识别物种 | `Cuculus canorus`，中文名“大杜鹃” |
| Lyrebird 索引 | `species_index=9` |
| 多轮置信度 | 约 `0.929–0.999`，其中一次为 `0.9987754225730896` |
| 播放日志 | 多轮 `app: solo started index=9` |
| 结果页 | 中文名、拉丁学名、命名者与年份、贴纸、置信度和单鸟合成动画 |

这些数值只代表当前音源和环境，不是对所有真实鸟叫、音量、距离或噪声条件的识别准确率承诺。

## 3. 暗绿绣眼鸟与播放规则

暗绿绣眼鸟 `Zosterops simplex` 的完整资料页和独奏已验证：

- 中文名“暗绿绣眼鸟”，命名者与年份 `Swinhoe, 1861`。
- 一次置信度为 `0.6885204315185547`，设备返回 `app: solo started index=114`。
- 早期版本在置信度 `0.5834564566612244` 时曾返回 `playback rejected`；按后续产品要求，当前规则已改为**进入结果页且该鸟有合成音就直接播放**，不再以 60% 置信度额外阻止播放。
- 低于 60% 且没有完整缓存时仍返回雷达页；60% 目前用于是否准备新的物种资料。

月份和地区属于观鸟记录统计，不代表绝对栖息规律。缺字段、缓存失败和无合成音不能使用其他鸟替代。

## 4. 普通路由器局域网

当前拍摄方案不使用 ESP32 AP 热点，Mac 不切换原网络：

- Mac 地址：`192.168.2.27`。
- ESP32 STA 地址：`192.168.2.28`，TCP 端口 `8765`。
- 实际检查到 `192.168.2.27 → 192.168.2.28:8765` 为 `ESTABLISHED`，并完成多轮识别。
- `perch.local` 曾成功解析到开发板；当前环境也出现过 mDNS 解析不稳定，因此实机验证和拍摄启动命令使用已确认的直接 IP 作为回退。
- 路由器凭据只在烧录时通过环境变量注入；未发现真实密码写入待提交源码。含个人凭据的本地构建不作为发布镜像提交。

Wi-Fi 仅替代原串口传输层，PBRD 帧、候选筛选、手动起停和结果页协议不变。BirdNET 在 Mac 离线运行，DJI 音频直接进入 Mac。

## 5. 短录音与按钮行为

实测中出现过多轮 `DJI recording shorter than 3 seconds`。此时 BirdNET 不会开始有效识别，设备可能停留在 AI 等待宿主结果，宿主会尝试回传错误结果。

当前操作约定：

- 第一次按 `IO18` 开始录音，第二次停止；建议约 6 秒，避免连续短按。
- 不足 3 秒取消并返回 `STBY`，日志为 `app: manual record cancel`。
- 识别中短按可中止并重新开始；结果页短按返回雷达。
- 正常识别超时上限为 120 秒，不能把短录音失败当成模型识别缓慢。

## 6. 错误与降级行为

- 资源下载/生成失败：`cacheStatus=3`，显示“资料获取失败 已降级”。
- TF 读写失败：协议 `error=4` 映射为 `cacheStatus=4`，显示“TF 读写失败 已降级”。
- 缓存未命中、缓存损坏、无贴纸、无补充资料和无合成音分别呈现，不混用新旧配对。
- 无合成音显示“暂无该鸟合成音”，不能播放其他鸟。
- 录音、上传和推理期间保持静音；结果页才允许恢复独奏。
- 已进入结果页且该鸟有合成音时直接播放，不再以 60% 置信度额外阻止播放。

## 7. 自动检查

```bash
for test in tools/verify_*.py; do .venv/bin/python "$test" || exit 1; done
./scripts/build-firmware.sh
cd web && npm run check && npm run build
```

上述命令已通过。`svelte-check` 为 0 errors / 0 warnings，Web Serial 生产构建成功。`npm install` 报告依赖树中存在漏洞公告，本次未使用 `npm audit fix --force` 擅自升级或改写依赖。

早期 v1.2 单地图开发分支曾跑通全部主机验证脚本和正式固件构建；当前候鸟航班版本的最新验证以第 9 节为准。自动检查不等同于真实 API 或整板验收。

## 8. 尚未覆盖或需保留的限制

- BirdNET 对所有真实鸟叫、合成鸟叫和噪声环境不保证正确识别；错误识别本身不能视为传输故障。
- mDNS 的可用性受路由器和系统影响，不能保证所有环境都能使用 `perch.local`；必要时使用实际 DHCP 地址。
- 一次后续串口重连出现无启动日志、esptool 无法握手，需要重新插拔 USB；该现象记录为连接中断，不算作 BirdNET 结果。
- 尚未实际执行 TF 卡拔卡和 SD 满专项测试；这些场景只有协议错误映射和主机测试，不写成实板通过。
- 多轮识别不表示长期老化测试。多指触控、电池长运行和高能量鸟叫削波仍需专项验证。

## 9. v1.2 当前验证与未决验收

当前方向为程序化雷达与“候鸟航班”详情。MiniCPM 生成全部参考资料、典型迁飞路线、杭州联络经停、当前参考状态和动态塔台播报词，VoxCPM2 使用授权 clone 音色在进入详情后自动播报一次。地图使用 PRTE 有向航线，杭州高亮；留鸟不画迁飞箭头。上传、推理和准备阶段全部显示 `AI`，不再显示 `TX`。不调用 GBIF，不生成月度页、合成音页、简介页或 MP4，也不需要 Lyrebird 仓库或 `PERCH_LYREBIRD_DIR`。v1.2 尚未发布，不能用 v1.1 的实测结果代替新版本验收。

已实际执行：

- 真实 MiniCPM 已生成大杜鹃完整 `{profile, route, tower, narration}` 并通过校验：保护等级 NT，路线为“北方繁殖地 → 中部经停区 → 杭州联络经停 → 西南经停区 → 南方越冬地”，共 5 个节点；杭州粗坐标为 30.25°N、120.15°E，`towerIndex=1`，迁飞时段 4–8 月，参考航程约 4500 公里，当前状态为越冬期。以上是 AI 参考内容，未作为真实观测轨迹。
- 动态播报词为“杭州塔台注意，大杜鹃当前为越冬期，杭州作为联络经停地。请报告所在区域与高度，保持安全间隔。”真实 VoxCPM2 已生成 48 kHz 单声道 PCM，共 491520 帧、10.24 秒；平均音量约 -11.8 dB、最大约 -0.4 dB，确认非静音。结果位于忽略的 `.superpowers/birdnet-cache/migration-check/`。
- 用户授权 clone.mp3 已转换为 5 秒、22050 Hz、双声道、16-bit PCM WAV，大小 441078 字节，满足 600 KB 参考音限制；文件位于忽略的 `.superpowers/birdnet-cache/voice/clone.wav`，未写入仓库或清单。
- PRTE、`structureVersion=migration-tower-1`、`generatorVersion=7`、路线角色、杭州插入顺序、留鸟退化、profile 新字段、缓存版本和根恢复均有主机检查。静态包仍按贴纸、航线、profile、配音、包清单、共享底图、根指针的顺序提交，根 `detail.txt` 最后写入。V1.2 贴纸按 alpha 与标题栏合成，V1.1 黑底不变；详情使用 PSRAM 整页帧缓冲一次刷新，全球地图只保留角色符号、连线和箭头，不显示节点文字。
- 此前 migration-tower 阶段的全量 `tools/verify_*.py` 已实际运行并全部通过，包括 54 项桥接测试、PRTE 与路线校验、MiniCPM/VoxCPM2 合同、缓存恢复、雷达、详情播放器和 12724 个音节；历史日志为 `.superpowers/sdd/2026-12-05-perch-migration-tower/test-logs/full-regression.log`。其中真实大杜鹃音频 smoke 因未设置 `PERCH_CUCKOO_WAV` 而按既有规则跳过，不记为通过真实鸟声识别。三层详情页当前回归另见本计划 `2026-12-05-perch-detail-presentation/test-logs/full-regression.log`，不得用历史结果替代最新结果。
- 首次真实设备传输在语音末包 `901632/903212` 后发生 `ACK timeout type=5 sequence=1764 offset=903212`，因此未提交根指针，只读查询为 `detail_validated=False`，没有把这次传输记为成功。
- 根因定位：末包 payload 为 44 字节，宿主按 64 字节分段写入后，20 字节头与 44 字节 payload 恰好占满首段，4 字节 CRC 单独落到下一段；固件收完 payload 后却只等待 CRC 2 ms。`tools/verify_birdnet_link.py` 新增 CRC 分片预算检查，已观察修改前失败、将末尾 CRC 读取预算改为 5000 ms 后通过。正式固件已重新构建并烧录到 `/dev/cu.usbmodem3101`，hash 校验通过，镜像 2672432 字节。
- 使用相同 903212 字节语音和 512 字节分块仅补传语音、包清单与根指针，末包已越过原失败点，随后 kind=6 和 kind=7 均提交成功；设备只读 `DETAIL_QUERY` 返回 `detail_validated=True`，配方为 `62096569d92d206b`。日志为 `.superpowers/sdd/2026-12-05-perch-migration-tower/test-logs/device-migration-detail-retry.log`。

当前三层页面与模型缓存的新证据：

- 2026-12-05 最新全量 `tools/verify_*.py` 已重新执行并全部通过，日志为 `.superpowers/sdd/2026-12-05-perch-detail-presentation/test-logs/full-regression-uniform-layout.log`。其中桥接为 57 项测试，另有 PRTE、缓存、三层详情播放器、MiniCPM/VoxCPM2、2423 个中文鸟名和 12724 个音节检查；真实大杜鹃音频 smoke 仍因未设置 `PERCH_CUCKOO_WAV` 而按规则跳过。
- 最新三层固件已构建并烧录到 `/dev/cu.usbmodem3101`，hash 校验通过，应用镜像为 2675392 字节，低于 3 MB factory 分区限制。自审发现 Web Serial 合并镜像曾停留在 12 月 4 日旧版，已用项目标准脚本重新生成；当前合并镜像为 2740928 字节，并通过逐字节比较确认其 `0x10000` 处包含完全相同的 2675392 字节应用镜像。`npm --prefix web run check` 为 0 errors / 0 warnings，`npm --prefix web run build` 成功。合并步骤在本机需按项目既有说明使用 `PYTHON="$HOME/.platformio/penv/bin/python" ./scripts/build-firmware.sh`，避免项目虚拟环境缺少 `intelhex`。
- 第一轮实机反馈已认可三层页面的整体效果。随后仅按照片微调间距：路线宽度按真实内容计算以消除偏左，两处箭头相对文字上移 5 px，四行位置最终统一为 `{16,61,106,151}`，行距均为 45 px，首行顶部和末行到黄线的间距均为 22 px，地图起点改为 `MAP_Y=270`，底部说明上移到 `y=442`，并清理地图下方的旧帧区域。对齐复核还发现贴纸画布中心比四行整体墨迹中心低约 9 px，已将正常贴纸和低内存回退绘制统一从 `y=32` 调整为 `y=23`，随后按用户反馈将贴纸放大到 176×176、绘制位置最终改为 `x=32,y=14`，与四行整体中心保持一致，四行右移 12 px 到 `x=236`，右侧可用宽度相应调整为 228，右边界仍保持在 464。最新画面仍需用户确认，不能把第一轮对整体效果的认可当作对这些微调的验收。
- 当前可用配方为 `535b8df327c163a0`，设备只读查询已返回 `detail_validated=True`。真实 MiniCPM 参考数据位于忽略的 `.superpowers/birdnet-cache/presentation-check/reference.json`，路线包含“西伯利亚南部繁殖地 → 印度及东南亚越冬地”、4–8 月和约 9000 公里；真实 VoxCPM2 PCM 位于同目录 `narration.pcm`。
- 页面已改为三层机票式布局：上层贴纸和中文名，以及“起飞”“航程”“经停：杭州塔台”；中层独立深色航线栏以暖黄色居中显示路线并保留“繁殖地/越冬地”；下层全球地图只用符号、连线和箭头，不显示节点文字。保护等级字段仍保存在 profile，但页面不再展示保护圆点或代码。
- DJI 默认输入改为按名称 `:Wireless Mic Rx` 打开；实际 `ffmpeg` 检查为 48 kHz stereo 音频，不再误选 iPhone 相机。正常静音不再反复关闭和重建 I2S；`verify_audio_clock.py` 原先仍要求 `s_i2s.end()` 的过期断言已按当前设计修正，并与 `verify_audio_stream.py` 的常驻总线检查保持一致。

仍需真实输入和实机完成：
- 最新三层画面、路线栏居中、两处箭头垂直居中、杭州高亮、进入自动一次播报、短按重播、长按返回和克隆听感仍需用户实机确认。
- 尚需两轮 GPIO18 录音→识别→候鸟航班详情，并验证第二次同配方不重复调用 MiniCPM/VoxCPM2、宿主断开后继续播放，以及新包传输中断后的旧包恢复。
- 用户报告的按键音卡顿需要在新固件上单独复测，不能混入“详情已修复”的结论。
- 上述事项未完成前，不宣称 v1.2 已完成或通过整板验收。

## 10. 早期原型验证（历史）

早期串口/板载 PCM 原型还完成过黑顶山雀 `Poecile atricapillus` 识别、首次资源提交、第二次缓存命中和独奏：

- 48 kHz、16-bit、单声道，每窗口 288000 字节。
- 黑顶山雀多轮置信度约 `0.728–0.863`，Lyrebird 索引 `1`。
- 首次资源提交 392 个 256 字节块，`FILE_END offset=100352 error=0`。
- 第二次 `CACHE_QUERY offset=100352 error=0`，未重传贴纸或 meta。
- 有效日志 `app: solo started index=1 confidence=0.859`。

早期五窗口自动重试、旧页面尺寸和旧播放阈值只用于说明开发过程，不代表当前 v1.1 的手动起停和界面行为。

## 11. 雷达反馈与过渡优化

本轮先通过实机分阶段计时定位，再实现优化。诊断日志为 `.superpowers/sdd/2026-12-05-perch-detail-presentation/test-logs/device-radar-diagnostics.log`：

- 按键音文件约 0.653 秒，首个有效声音约 47 ms；本轮设备 `click stop+start` 为 2 ms。雷达整帧约 58–61 ms，不存在音频初始化必然耗时 1 秒的证据。
- 黑屏阶段记录为：`stop+clear=14 ms`、三类缓存查询累计 `5157 ms`、贴纸与共享地图读取再累计 `5651 ms`、map+profile `5682 ms`、详情 render `11431 ms`、正式 narration `11446 ms`。主要慢点是重复完整缓存校验和详情渲染，不是 VoxCPM 下载。

已实现并通过主机检查：

- `cacheLookup`、`cacheLookupDetail`、`cacheLookupWorld` 对完全相同的 key 复用首次完整验证结果；任何 `cacheWriterBegin` 清空全部 memo，禁止旧结果覆盖新写入。
- GPIO18 处理前移到网络轮询之前；静态雷达网格只初始化一次。AI 显示 `TGT=01`、模拟 `SIG=75%`，每次进入 AI 都在雷达圆内重新随机选择琥珀黄四角锁定框的位置，每约 300 ms 显隐切换；REC 不显示锁定框。
- 新媒体 kind=17 `/media/tower.wav`，宿主首次生成后按 CRC 查询。固定短话术为“杭州塔台正在连线中，请保持监听。”设备复位后 TCP 尚未就绪时，准备过程最多重试三次，不再因首次连接失败永久跳过上传。
- AI 雷达阶段不播放过渡话术。进入详情连线页时先显示“杭州塔台 · 正在连线中”，再播放短话术；正式播报前停止过渡流。生成或读取失败只记录并回退原流程。
- `tools/verify_transition_audio.py`、58 项桥接测试、缓存与详情播放器检查、正式固件构建均通过。最新两轮实机验收尚未完成，不把主机结果写成按键听感、连线显示或正式播报的实板通过。

补充验证：全量 `tools/verify_*.py` 已在日志目录修正后重新执行并全部通过，日志为 `.superpowers/sdd/2026-12-05-perch-radar-transition/test-logs/full-regression.log`。正式固件已烧录，应用镜像 2677760 字节，hash 校验通过；Web 合并镜像包含相同应用字节。`tower.wav` 为 790316 字节，首次 kind=17 未命中后完成补传，随后重启桥接未再出现缓存 miss 或重复上传，确认设备已持有该资源。两轮实机交互仍以用户反馈为准。

残影修复记录：首轮静态网格优化把工作画布中的旧余辉一并保留，实机照片出现整盘变绿。已改为独立静态底图，每帧先恢复工作画布再合成动态余辉；分配失败时回退逐帧重画静态网格，不牺牲正确性。新增“不得累积残影”回归断言，最新全量回归通过，日志为 `.superpowers/sdd/2026-12-05-perch-radar-transition/test-logs/full-regression-afterglow-fix.log`。已重新烧录，实机正常扫描观感待用户确认。

实机确认：用户随后确认“恢复了正常扫描”，雷达全绿残影问题已在目标板上关闭。后续仍需完成过渡话术、连线提示及两轮完整交互验收。

按键与锁定框二次修正：按键 PCM 裁去 40 ms 前导低电平，首个 >=500 的采样点提前至约 7.35 ms，保留原音频其余内容；GPIO18 仍在网络轮询之前处理，且按键音先于状态切换。品红目标标记改为 3 px 四角线段，中央镂空并保留加号，AI 处理期间持续闪烁，不再在 RESULT 入口提前清除。AI 雷达阶段不播放过渡话术，`/media/tower.wav` 只在详情连线页播放。相关音频、UI、应用状态和过渡资源检查均已通过，最新实机体感待用户确认。

最新时序与批量读取验证（2026-12-05）：

- `serial-button-timing-throttled.log` 实测 GPIO18 边沿为 24608451 µs，首块 PCM 为 24620638 µs，相差 12187 µs；另一次流启动到首块 PCM 为 5924 µs。当前固件未复现一秒输出延迟，最终听感仍需用户在最新版本确认。
- `serial-ai-freeze-retry.log` 定位到逐字节 Wi-Fi 读取使每个 2048 字节 payload 耗时约 224 ms、主循环约 300 ms。`readExact()` 已改为只批量读取当前已有字节，协议、CRC 与 5000 ms 异常分片预算不变；新增回归断言先失败后通过。
- 短版 `/media/tower.wav` 为 282284 字节，文本为“杭州塔台正在连线中，请保持监听。”连线页先显示文字再播放；AI 锁定点每次在圆内重新随机取样。全量 `tools/verify_*.py` 已通过，日志为 `.superpowers/sdd/2026-12-05-perch-radar-transition/test-logs/full-regression-bulk-link.log`；58 项桥接测试、全部功能脚本与 12724 个音节通过，真实杜鹃 smoke 因未配置 `PERCH_CUCKOO_WAV` 跳过。Web 合并镜像逐字节核对一致，Web 检查 0/0、生产构建成功。完整实机识别和两轮视觉/听感验收仍未完成。

## 12. 预载连线、持续 AI 与详情按键音

- 用户已实机确认 AI 后半段处理反馈、连线文字与语音紧接，以及两行同款粗体双居中均已实现。日志同时保留每次缓存查询、详情加载和首块 PCM 的耗时，不再把 BirdNET 推理与设备端校验混为一谈。
- 后续将锁定色改为琥珀黄，右上角 AI 改为约 2 秒呼吸；连线页第二行明确为“连线中，请保持监听”。短话术 PCM 与连线位图均在开机预载，避免字体渲染和 TF 争用延迟。CRC/manifest 校验通过 `cacheSetProgressCallback(serviceRadar)` 保持扫描，进入详情加载后停止雷达回调。
- 详情页按下立即播放按键音；短按等待 `clickSoundBusy()==false` 后重播塔台 narration，避免两种音频互相截断；长按至少 1000 ms 返回的行为不变。
- 最新全量 `tools/verify_*.py` 已通过，日志为 `.superpowers/sdd/2026-12-05-perch-radar-transition/test-logs/full-regression-amber-breathing-detail-click.log`；58 项桥接测试、全部功能脚本和 12724 个音节通过，真实杜鹃 smoke 因未设置 `PERCH_CUCKOO_WAV` 跳过。固件已烧录且 hash 校验通过；Web 合并镜像逐字节一致，Web 检查 0/0、生产构建成功。新配色、呼吸和详情按键音的实机验收仍以用户本轮反馈为准。

## 13. 两段式塔台联络定稿

- 用户已确认“通用建立联络 → 具体航班航线通报”的角色逻辑。第一段固定为“候鸟航班，杭州塔台正在与你建立联络，请保持收听。”；详情以具体鸟名作为呼号，结构为“呼号与杭州塔台 → 联络建立 → 参考航线与杭州经停 → 请报告当前区域与飞行状态，保持频道畅通”。两段均只由塔台发话，不模拟小鸟回答。
- 连线页两行固定为“杭州塔台 / 联络建立中，请保持收听”。实测 size=3 行高 52 px；旧 120 px 位图使第二行底部达到 124 px，导致整行被裁掉。现改为 480×128、屏幕 y=176、第二行块内 y=76，确保第二行完整显示且整体双居中。
- `generatorVersion=7` 使旧科普式 narration 失效；MiniCPM 校验必须包含“联络建立”和“请报告”，并保留鸟名、杭州、塔台及航空安全边界。大杜鹃定稿示例为“大杜鹃号，杭州塔台。联络建立。你的参考航线为西伯利亚至印度及东南亚，杭州为联络经停。请报告当前区域与飞行状态，保持频道畅通。”
- 新版固定 PCM 需重新生成、按 CRC 上传 kind=17 并开机预载；真实 MiniCPM/VoxCPM2 详情和两轮实机听感待本轮确认，不以主机测试替代。

### 航线短标签、真实居中与 CRC 性能复核

- 新详情使用“西伯利亚针叶林”和“印度半岛与东南亚”，按原字号计算路线总宽超过 480 px，目的地被挤出屏幕，并非数据缺失。按用户最新要求不缩字号，将两地归纳为“西伯利亚”和“印度及东南亚”；其他地点以 6 字短标签兜底，繁殖地/越冬地后缀与箭头保留。
- 连线两行实际墨迹为 top=9、bottom=121。原 y=176 时中心为 241 px，现将位图起点改为 y=175，使真实墨迹中心为 240 px；没有凭感觉扩大偏移。
- 新配方实时生成与设备 CRC 阻塞同时存在。上一份 1.65 MB narration 的 `cacheLookupDetail` 为 4811003 µs。CRC-32 已改为共享 256 项查表实现，保留标准向量、分段输入与空输入回归；实际耗时和流畅度以本轮缓存命中的实机结果为准。

### 省略号边界修正

- 用户实机发现“印度及东南…越冬地”。根因是短标签兜底把刚好 6 字的“印度及东南亚”也截成 5 字加省略号，并非缓存或数据错误。
- 现改为 6 字以内完整保留，超长才截短且不再输出省略号；回归覆盖该边界。固件已重新烧录并通过 hash 校验，全量回归和 Web 构建均通过，目的地完整显示以用户最新照片/反馈为准。

## 14. 默认语速、无线电效果与 TCP 优化复核（2026-12-06）

- 黄色目标坐标仍在进入 AI 时立即随机选择，但目标框延迟 100 ms 绘制；按键音、TGT、SIG 和扫描线不延迟。相关检查先失败后通过，并消除新增 int16 收窄警告。
- 塔台连线与详情播报使用设备端 `RADIO` 模式：约 300 Hz 高通、两级约 3400 Hz 低通、轻压缩、弱底噪及起止咔哒声。数值实测 50 Hz RMS=1469.04、1000 Hz=6480.99、8000 Hz=2003.12，静音底噪、限幅和重置检查通过；按键音和鸟类合成音使用 `NONE`。
- 原始 `clone.mp3` 已完整转换为 19.121625 秒、16000 Hz、单声道、16-bit WAV，大小 611970 字节，未使用旧 5 秒裁剪版。完整逐字稿通过 `ref_text` 发送；参考 WAV/5 MiB 边界、请求、SSE 和缓存版本检查通过。用户反馈加速偏快后，已移除“语速稍快”，当前仅保留“专业、冷静的塔台管制员语气”，使用模型默认语速；`generatorVersion=9`、固定连线版本 `0000000000000003`，避免旧加速缓存命中。
- 用真实录音分别补测：BirdNET 1.025 秒，鸟类资源准备再增加 0.263 秒，MiniCPM 再增加 2.936 秒，VoxCPM2 再增加 2.169 秒，总计 6.393 秒。模型本身不是此前几十秒等待的主要部分。设备 183 次 2048 字节读取另累计 26.353 秒，平均 144 ms，瓶颈主要在分包传输与设备校验。
- Wi-Fi 优化为整帧一次 `sendall()` 和每次连接设置 `TCP_NODELAY`，串口仍保持 64 字节写入，2048 字节分包与逐包 ACK 不变。全量 `tools/verify_*.py` 已通过，日志为 `.superpowers/sdd/2026-12-06-tcp-wifi-throughput/test-logs/full-regression.log`。
- 同一 `tower-transition-v3.wav`（324620 字节）A/B 实传：模拟旧 64 字节写入耗时 13.464 秒，优化后耗时 8.036 秒，减少约 40.3%；两次均通过设备 CRC `6c99549d` 校验。日志为 `device-tcp-legacy-64b.log` 和 `device-tcp-optimized.log`。此结果只证明当前 TCP 优化有效，不把 8 秒解释为局域网理论带宽，也不引入 UDP。
- 最终默认语速听感、无线电效果、缓存命中播放及完整两轮交互仍需用户确认，不以主机测试和 CRC 结果代替实机验收。

### memo 与 4096 分包补充证据

- memo 未命中的根因是主机查询 `Cuculus_canorus` 与详情 `Cuculus canorus` 的原始字符串不同。现两类 lookup 在比较和存储前统一通过 `scientificPathName` 规范化；回归先失败后通过。实机 `detail: cache queries` 从 4414 ms 降至 53 ms，完整文件校验仍保留。连线阶段约 3.54 秒，固定连线语音约 3.68 秒，用户已观察到语音尚未结束便进入详情；连线页是否保留暂由用户暂缓决定。
- `LINK_MAX_PAYLOAD=4096` 和主机 `PERCH_FILE_CHUNK=4096` 的测试覆盖 4096+904 字节分包及 4097 拒绝。初次同时把串口 RX 扩至 8192 时，mDNS 任务栈分配失败，第 34 包发生 ACK 超时；恢复 RX=4096 后同文件完整成功，证明是额外内存分配问题，不是分包格式问题。
- 同一 324620 字节 WAV：2048 整帧写入为 8.036 秒，4096 分包为 5.991 秒，后续再快约 25.4%，CRC `6c99549d` 验证通过。日志为 `device-tcp-4096-retry.log` 和 `serial-tcp-4096-retry.log`；后者无 mDNS 分配失败、payload 超时或 NACK。
- 最新全量回归日志为 `.superpowers/sdd/2026-12-06-tcp-wifi-throughput/test-logs/full-regression-4096.log`。固件应用 2680432 字节，已烧录且 hash 校验通过；Web 合并镜像应用段逐字节一致，Web 检查 0/0、生产构建成功。完整识别流程仍以用户实际操作为最终确认。

### PSRAM 与 8192 分包补充证据

- `Frame.payload` 已改为 `linkInit()` 中一次性分配 `LINK_MAX_PAYLOAD=8192` 字节的 PSRAM，生命周期内复用；失败时拒绝 payload 读取，不做每帧动态分配。内部 RAM 的静态占用比 4096 内联方案减少约 4 KB。
- 主机测试覆盖 8192+1808 字节分包、8193 拒绝、PSRAM 一次性分配和空指针防护。全量回归日志为 `.superpowers/sdd/2026-12-06-tcp-wifi-throughput/test-logs/full-regression-8192.log`。
- 同一 324620 字节 WAV：4096 分包 5.991 秒，8192 分包 5.652 秒，再快约 5.7%，收益明显递减；CRC `6c99549d` 验证通过，串口日志无 mDNS 分配失败、payload 超时或 NACK。日志为 `device-tcp-8192.log` 和 `serial-tcp-8192.log`。
- 固件应用 2680544 字节，已烧录且 hash 校验通过；Web 合并镜像应用段逐字节一致，Web 检查 0/0、生产构建成功。当前建议稳定在 8192，不将 16384/32768 的账面帧数减少当作必然提速。

## 15. 去黑屏、持久缓存、mono 与批量 ACK 验收（2026-12-06）

已完成的自动检查与实传：

- 全量 `tools/verify_*.py` 已实际执行并全部通过，日志为 `.superpowers/sdd/2026-12-06-perch-flow-cache-status/test-logs/full-regression.log`；其中桥接为 64 项测试、协议为 9 项测试，真实大杜鹃音频 smoke 因未设置 `PERCH_CUCKOO_WAV` 按既有规则跳过。
- 标准脚本 `PYTHON="$HOME/.platformio/penv/bin/python" ./scripts/build-firmware.sh` 成功。应用镜像 2680656 字节，SHA-256 `2e38f1dd6c589052bb3dc9677161df6058e493f7625e054b8887d3e791126504`；Web 合并镜像 2746192 字节，已逐字节确认 `0x10000` 处应用段完全相同。`npm --prefix web run check` 为 0 errors / 0 warnings，生产构建成功，`git diff --check` 通过。
- 新 narration 为 22050 Hz、16-bit、mono，`generatorVersion=10`；旧 stereo 保持兼容。用于 A/B 的 mono WAV 实测 162332 字节、81144 帧、CRC32 `8604c692`，相同时长的数据载荷为 stereo 的 50%。
- 同一 mono WAV 的稳定同状态实传对照：`PERCH_ACK_BATCH=1` 为 2.860 秒，`PERCH_ACK_BATCH=4` 为 2.292 秒，耗时减少 19.9%；另一次批量为 2.417 秒。两次批量均通过整文件 CRC 与 FILE_END 原子提交。首次烧录后的冷态测试曾出现 155.394 秒和第二批 ACK 超时，未计为成功，也未用于提速结论；完整重启后才进行上述复测。日志为 `ab-batch*.log` 与 `serial-ab-debug.log`。
- 任务 1–4 的 RED→GREEN 检查和最终测试均已记账到 `.superpowers/sdd/2026-12-06-perch-flow-cache-status/progress.md`。目标框、状态文字、无黑屏、通用提示音、缓存版本和 mono/stereo 兼容均有主机回归覆盖。

仍需真实 GPIO 完成的最终验收：

- 正式 Wi-Fi 桥接已启动，但首轮 270 秒观察仅收到雷达帧，尚未收到 REC/AI 事件，因此首次识别、第二次缓存命中和重启后命中仍不能记为完成。
- 首次需确认 BirdNET/MiniCPM5/VoxCPM2/WAV/详情加载依次显示、无黑屏、通用提示音只播一次，资源完整写入 TF；第二次及重启后需确认不调用模型、不传 WAV、显示缓存命中并在提示音自然结束后播放详情。
- mono 实机听感、去黑屏后的实际画面及首轮冷态异常的连接恢复仍需本轮实机证据，不以主机测试或单次 FILE_END 代替整板验收。

## 16. 可靠 UDP、流式首播与实机交互验收（2026-12-06）

### 已验证的传输与播放

- UDP 不是裸发送：每个 datagram 一个完整 PBRD 帧，双向默认 1200 字节，最多 4 帧一批，ACK/NACK、超时重传、去重和整流 CRC 均保留。桥接现有 77 项测试覆盖 DATA/END ACK 丢失、NACK、重试耗尽、RESULT ACK、随机事务号和 MTU 分包。
- 同一 162332 字节 mono WAV（CRC32 `8604c692`）连续四次完整实传通过，分别耗时 2.807、2.562、2.638、2.548 秒；FILE_END 与 CRC 均成功。冷态失败和旧 TCP 日志不混入该结论。
- 8192 字节 LIVE_DATA 曾连续 ACK 超时，单变量改为 1200 后，真实 VoxCPM2 首块 1.058 秒到达，472752 字节整流在 4.654 秒内完成 END CRC。
- 真实 GPIO 完整链路日志 `gpio-mtu-dma-device.log`：板载录音 `mic: captured 288000 bytes`、`link: PCM complete`；实时详情 `live playback start`；`live: END bytes=515088 frames=257544`；随后有独立 `detail: live replay start`，证明首播和当次重播均使用同一 PSRAM 音频，不重新调用模型。对应宿主日志 `live stream complete: bytes=515088 elapsed=6.825s`。
- 第二次按键音已确认可听见；采集在按键音结束后开始。实时详情不再因 LIVE_AUDIO_BEGIN 的 4 秒渲染超时或 I2S DMA 分配失败而回退 V1.1。播放恢复改为复用通道并重配 22050 Hz 时钟/槽位，不反复释放和申请 DMA。

### 雷达与详情数据修正

- `N/E/S/W`、`TGT/SIG` 只在初始化或 reset 绘制，删除副标题及其逐帧背景清屏。用户已确认 N 稳定。历史版本曾显示 `WAV UDP → DETAIL`；最终实时路径只保留 `STBY → REC → BirdNET → MiniCPM5 → VoxCPM2`，不再插入 `CACHE`、`WAV UDP` 或 `DETAIL`。
- 身份缓存升级为 `formatVersion=3`，透明贴纸按标题栏 RGB(16,62,82) alpha 合成；v2 黑底缓存失效后重新生成。
- MiniCPM 早期曾返回 tower 字段错误、非字符串 profile、超长 bodyText、非法 movement/month、泛化端点。提示词和校验已明确字段、类型、长度、枚举、具体地名和完整迁徙路线，真实复测已返回 `西伯利亚 → 四川盆地 → 杭州 → 印度`，migrationWindow=`4–8月`。
- `distanceText` 现按原始路线坐标计算，不包含杭州阳台绕行；`departureDate` 明确标注“仿真”，不是实测起飞日期。杭州只负责经停引导，不替换原始起点或终点。相关离线回归、LIVE_DETAIL 校验和固件编译均通过。

### 尚需继续确认的实机项目

- 新版透明贴纸、完整端点、坐标航程和仿真日期的最终目视效果，需要新一轮详情页照片或用户确认，不能只凭模型输出和主机测试定稿。
- 下一次识别的新 session、新进近数据与新语音，以及重启后仍重新生成，需要继续按真实 GPIO 验收。当前证据只覆盖一次成功首播及其当次重播，不能冒充三轮验收。
- 最终全量回归、Web 镜像应用段一致性和停止后台任务记录，以本计划最终命令和 `progress.md` 为准。

## 17. 分片渲染、最终状态词与流式复测（2026-12-07）

本节 supersede 第 16 节中关于 `WAV UDP/DETAIL` 和待验项目的旧记录。

- 真实 GPIO 流程使用 MacBook 内置麦克风，大杜鹃 BirdNET 置信度为 0.92997。实际绘制到屏幕的状态依次为 `STBY → REC → BirdNET → MiniCPM5 → VoxCPM2`；实时 `prepare_live()` 不再发送 phase0 的 `CACHE`，也没有 `DETAIL/WAV UDP`。日志：`bold-cache-device.log`、`bold-cache-bridge.log`。
- 详情资源读取在 `map+profile=206 ms` 完成。首帧分片绘制总计 1187 ms，最大单片 164 ms；起飞 72 ms、航程 82 ms、经停 69 ms、起点及路线测量 164 ms，其余鸟名、目的地、世界图、路线节点、缓存脚注和最终推送各自均低于 50 ms 的慢片记录阈值。
- 性能演进均来自实机日志：初版分片 6778 ms/maxSlice 874 ms；公共字形空闲预热及宽度缓存后 3623 ms/maxSlice 877 ms；固定脚注预绘制后 2691 ms/maxSlice 495 ms；粗体字形复用后 1187 ms/maxSlice 164 ms。不能把移动公共字形和固定脚注到开机空闲期描述为总计算量消失；脚注预热在待机一次性发生，日志约 942 ms。
- 固定脚注缓存后来调整为 PSRAM 中 480×40 RGB565 图像，与直接绘制的原 480×22 区域逐像素一致，可见文字在完整底栏内垂直居中。粗体 size=2/weight=700 字形最多缓存 96 个，测量与绘制共享同一光栅化结果，容量耗尽后回退原 FreeType 路径；真实字体回归验证宽度和像素不变。
- VoxCPM2 首块 1200 字节在流开始后 1.254 s 下发，完整 472752 字节在 2.889 s 完成；设备 `detail: live playback start` 位于两者之间，证明不是等整段 WAV 下载后播放。END 为 236376 帧，约 10.72 秒。随后实机出现独立 `detail: live replay start`，没有新模型调用。
- 每次新识别创建新 sessionNonce、时间戳和仿真进近数据，并重新调用 MiniCPM5/VoxCPM2；本次 session 为 `e66223464a169782`，与上一轮不同。模型生成具有随机性，机制保证每次重新生成，但不把“绝不偶然生成相同句子”当作额外保证；详情页当次重播必须复用本次 buffer。
- 最新全量 `tools/verify_*.py` 通过，其中桥接 84 项；日志 `bold-cache-full-regression.log`。正式构建应用段 2855984 字节，合并镜像 `0x10000` 应用段与 `firmware.bin` 逐字节一致；Web check 为 0 errors/0 warnings，生产构建通过，`git diff --check` 通过。
- 长期无操作后的 UDP 保活异常恢复仍需单独回归；本轮渲染验收不把该独立问题宣称为已经解决。

## 18. 雷达提示与无额外目标标记定稿（2026-12-07）

- 录音不足 3 秒使用 `SHORT REC`，BirdNET 置信度低于 0.60 使用 `LOW CONF`；均非阻塞显示 3 秒后自动返回 `STBY`，新识别和退出清除旧倒计时。其他错误不套用自动恢复。
- 用户实机否定目标光点方案后，最终删除 `drawLockMarker()` 及两处调用：不显示大四角框、小圆环、中心十字、扫过增亮或周期显隐。雷达只保留扫描、网格、`TGT/SIG` 和状态词。
- 定向 UI/应用/详情回归以及最新全量 `tools/verify_*.py` 均通过；固件已烧录，合并镜像应用段 2855760 字节与 `firmware.bin` 一致，Web check/build 和 `git diff --check` 通过。日志位于 `.superpowers/sdd/2026-12-07-perch-radar-feedback/test-logs/`。
- 截至当前记录，实机 `SHORT REC` 和 `LOW CONF` 场景尚未由用户执行，因此这两项只记为代码/回归/烧录完成，不写成实机验收通过。

## 19. 音频重复重配与卡顿修复（2026-12-07）

- 故障现场：第二次按钮音在输出启用阶段等待 6.024 秒并失败，随后 `LIVE_DETAIL` ACK 连续超时。检查确认旧实现每次启动音频都禁用、重配、重新启用 I2S，且写入可无限等待。
- 修复：`s_playbackNeedsRestore` 记录麦克风是否改变共享时钟；正常播放直接复用既有通道，只有录音后才恢复 22050 Hz。I2S 写入增加 250 ms 上限，恢复失败允许重试。相关时钟/流回归先失败后通过。
- 实机日志 `audio-recovery-device.log`：两次 `audio: playback restore ready`，按钮音启动分别约 2.976 ms、3.092 ms，不再出现输出启用失败或 6 秒阻塞。首播正常，详情分片绘制 1040 ms/maxSlice 164 ms；首块 1.388 s、整流 2.844 s；当次重播另见 `detail: live replay start`。
- 用户确认“一切正常”。全量 `tools/verify_*.py` 通过，正式构建应用段 2855792 字节与合并镜像一致，Web check/build 和 `git diff --check` 通过。正式 UDP 桥接保留为持续监听，不再使用 640 秒任务时限。
- 本次实机主要覆盖 Mac 外部音频输入、按钮音、实时首播和当次重播；板载麦克风改变共享时钟后的恢复路径保留，未冒充已覆盖该独立场景。此前 `SHORT REC` / `LOW CONF` 实机场景仍未单独验收。

## 20. 字幕文案本地保存（2026-12-07）

- 新增 `save_live_narration()`：每次识别把实际送入 VoxCPM2 的完整文案保存为独立 UTF-8 `.txt`，包含时间、鸟名、置信度、session 和全部仿真进近参数，便于后续视频字幕制作。
- 默认路径 `.superpowers/birdnet-cache/narrations/`，每次新 session 生成新文件，不写 TF、不覆盖历史；保存失败明确报错。
- `LivePreparationTests` 使用隔离临时目录验证两次识别生成两个文件、文件名含不同 session、正文与输入 VoxCPM2 的文本一致。全量桥接回归现为 85 项并通过。
- 新代码随下一次正式桥接启动生效；真实识别产生文件后再按文件名找到对应文案，不使用测试文本冒充真实生成结果。

## 21. 跑道防重复与 Mac 耗时统计（2026-12-07）

- 跑道从 01/02 扩展为 01–04，且每次排除上一次跑道，避免连续识别总是落在同一跑道。其余进近数据仍逐场随机，并随字幕文本保存。
- 新增 `tools/live_timing.py`：真实流程在 BirdNET、MiniCPM、LIVE_DETAIL、Vox 首块、设备首播和整流完成时打点，输出 `timings.jsonl` 与 `timings.csv`。每个场次只落盘一次，不把记录工作转移到 ESP32。
- `verify_live_timing.py` 使用确定时钟验证各段毫秒数、CSV/JSONL 一致性、低置信度记录和禁止重复写入；`verify_landing_approach.py` 验证 01–04 与相邻不重复。85 项桥接回归及按钮音恢复测试均通过。
- 测试产物与正式统计分离，正式数据从下一次真实识别开始记录。字幕和耗时均可用于后续视频数据整理，未以模拟时间冒充实测结果。


## 22. 新鸟种网络路径与全库预缓存（2026-12-07）

- 西伯利亚歌鸲 `Calliope calliope` 的 BirdNET 结果有效：两次置信度分别约 0.7047、0.7919，`speciesIndex=1090`。失败不是“只支持大杜鹃”，而是首次准备 `Calliope_calliope.webp` 时发生 TLS `Connection reset by peer`，尚未进入 MiniCPM。
- 对照实验确认：原始 GitHub 和 jsDelivr 在直连时均被重置，恢复系统网络配置后同一 `make_cache()` 约 2 秒成功，中文名为“红喉歌鸲”，贴纸为 100352 字节。MiniCPM/VoxCPM 继续由 `_DIRECT_OPENER` 显式直连，公共下载使用 urllib 默认系统网络配置，不再统一清除代理。
- 用户随后明确范围：不是 Lyrebird 的 2423 个合成音鸟种，而是 `huashu-bird-sticker` 全库。索引实测 `species=11011`、`stickers=11011`，完整配对且唯一 scientificName 也是 11011。
- `tools/precache_birds.py` 支持全库预缓存、1–8 并发、断点复用、RGB565/CRC/身份校验、失败清单与每 25 种进度。中文名以该库 `zh-Hans` 优先，本地名或英文名只作回退；旧缓存中文名不一致时重建。
- 自动回归：11 项预缓存测试和 90 项桥接测试通过。真实单种第一次 prepared、第二次 reused。全库后台任务已启动，最终 `failed=[]`、恢复桥接及新鸟种完整首播尚未完成，不在此记为全量验收完成。
- 用户提供的 `/Users/emwstudio/Downloads/huashu-bird-sticker-main` 已核对为 11011 张完整图片、缺失 0、约 735 MiB。新增 `source_root` 本地只读模式，不再逐张联网，索引 SHA256 以 `local-<sha256>` 记录；额外无网络回归通过。后续以本地全量任务报告为准。


### 全库预缓存最终报告

- 本地全量任务已完成，`precache-report.json` 为 `total=11011`、`ready=11011`、`reused=3775`、`prepared=7236`、`failed=[]`。
- 所有条目均通过 RGB565 长度、CRC、身份字段及库中文名校验；本地仓库只读，未修改用户下载的源文件。
- UDP 桥接已恢复。新鸟种完整首播与 TF 首次写入仍需真实 GPIO 验收，不能把 Mac 全量缓存直接等同于 TF 已全量缓存。


### 首次鸟种写入与完整实机复测

- 按钮音 UDP 诊断减负后，两次启动日志约 2–3 ms，REC 与雷达恢复正常；失败日志新增 ready/idle/TX/restore/I2S 状态。
- 首次写入新鸟种时，旧实现仅在 detail 下载路径创建 `/birds/<scientific>`，静态贴纸打开 `sticker.part` 因此返回 `error=4`。现所有写入先检查并创建 `/birds` 和物种目录，目录失败明确拒绝，TF 回归通过。
- 红喉歌鸲的 100352 字节贴纸与 499 字节身份资料随后完整提交，证明静态目录修复生效。
- 一次 MiniCPM 尾随文本导致 `detailStatus=3` 回退 V1.1，现错误保留实际尾随内容，未放宽 JSON 校验。
- 最终真实鸟种 `Turdus merula` 置信度 0.897877：贴纸与 482 字节身份资料完整提交，`detail: live playback start` 正常，`detail: live replay start` 也正常；字幕保存于 `narrations/20261207-154811-cdd3619c-Turdus_merula.txt`。这条才计为完整实时详情验收，低置信度或中途回退记录不计入成功。


## 23. 断网恢复与按键音频门控排查（2026-12-08）

- 断网后开发板 `192.168.2.34` 与 ModelBest 网络均可达，丢失的是 Mac UDP 桥接进程；只恢复桥接，没有把网络问题误判为设备复位需求。
- 故障轮两次按键分别出现 `stream start failed 26002 ms`、`28002 ms`，状态均为 `ready=1 idle=1 tx=1 restore=0 write=0`。该轮长录音识别为 `Human non-vocal`，且结果 ACK 超时，不计入成功识别统计。
- 排查发现运行期反复调用 `es8311_voice_mute()` 会进入 Arduino I2C 锁，底层锁等待为 `portMAX_DELAY`。正常播放现改为初始化时在 PA 关闭的前提下解锁 codec 一次，之后用静音 PCM 与 `PA_CTRL` 控制输出；运行和故障路径不再做 codec I2C 静音切换。相关音频回归先失败后通过，全部 36 个 `tools/verify_*.py` 脚本通过，正式固件已烧录且各分区 hash 校验通过。
- 用户随后确认按键音恢复。串口 `serial-audio-trace-20261208.log` 记录第一次 GPIO 边沿到首块 PCM 约 2.26 ms，第二次约 4.29 ms，两次流启动均成功，没有再次出现整秒级输出启用失败。
- 该轮 BirdNET 对 `Sitta canadensis` 的最高置信度为 0.443773，按既定 0.60 阈值进入 `LOW CONF`，没有进入 MiniCPM/VoxCPM2；因此本轮只验收按键音和低置信度分支，不冒充完整实时详情成功。烧录重启与串口连接会改变运行状态，长期待机后不再复现仍需后续观察，不能仅凭本轮宣布根因永久消除。


## 24. 苍头燕雀中国段与真实耗时统计复核（2026-12-08）

- 苍头燕雀实时路线增加明确约束：西西伯利亚繁殖，经新疆天山、内蒙古、河北，到杭州阳台经停，目的地湖南；保留 AI 参考、非观测轨迹属性。真实 MiniCPM 调用返回该路线，错误的境外路线会触发校验重试。
- `wait_ack()` 原先把等待期间收到的设备 `LOG` 只打印、不交给统计器，导致 `detail: sliced render` 和第一次 `detail: live playback start` 被跳过，直到用户之后重播才错误收尾。现 ACK 等待与主循环统一调用 `handle_device_log()`；新增回归先失败后通过，93 项桥接测试和全部 36 个验证脚本通过。
- 真实苍头燕雀场次 `75ec245ac29c4d0e` 置信度 0.991575，完整首播正常。`timings.jsonl` 已写入 `device_render_ms=407`、`birdnet_ms=1331`、`birdnet_to_playback_ms=5348`、`recognition_to_playback_ms=6679`、`minicpm_ms=3842`、`vox_first_chunk_ms=1261`。旧场次 `70dc5daf20c64f66` 的约 12 分钟首播统计属于本缺陷产生的坏数据，不得用于视频统计。
- 按键音在本轮完整流程中正常，串口记录流启动约 0.28–0.36 ms、首块 PCM 约 20 ms；但此前已复现 18/26/28 秒长阻塞，因此仍不得宣称间歇性问题永久根治。后续若复发，应保留发生前的串口/UDP 阶段日志再定位，不以一次正常轮次代替长期稳定性验证。
