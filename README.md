# 赛博鸟叫 · 浙江/杭州儿童友好版（ESP32-S3）

基于微雪 **Waveshare ESP32-S3-Touch-AMOLED-2.16**（480×480 AMOLED 触控屏 + ES8311 音频输出 + ES7210 双麦 + TF 卡 + 锂电池）打造的离线鸟类图鉴、鸟叫物理合成器与听声识鸟项目。

## 一键在线烧录（免安装环境）

推送到 GitHub 并开启 **Settings → Pages → Source: GitHub Actions** 后，GitHub Actions 会自动在云端编译 ESP32-S3 固件并发布在线烧录页面：

- 在线烧录地址：https://goddesskiller.github.io/cyber-bird-esp32/
- 使用 **Chrome / Edge** 打开链接，插上 Type-C 数据线即可点击按钮一键刷入固件。

## 核心功能

- **浙江 666 种极限满屏鸟图鉴（开机默认）**：
  - `408 × 408 px` 无边框巨幅花叔鸟贴纸（实机 3.30cm），顶部独立标题栏 100% 零重叠；
  - 小学识字基准生僻字淡黄色高亮注音（如 `白头鹎(bēi)`、`乌鸫(dōng)`、`珠颈斑鸠(jiū)`）；
  - 公园常见度星星 `★★★` + 按真实鸟鸣完整句数智能轮播（`叫1声 / 叫2声 / 叫3声 / 连续叫 / 已静音`）；
  - 全部 666 种浙江鸟 100% 支持本地 Lyrebird 物理建模发声（原种 + 属/科近亲声学匹配）。
- **杭州 510 种鸟专属「? 猜鸟」听声小游戏**：
  - 先藏图放鸟叫声，孩子轻点屏幕揭晓 408×408 巨幅贴纸与拼音鸟名，记录已猜只数。
- **全屏「森林晨鸣 / 群鸟合唱」白噪音模式**：
  - 纯黑 3D 星空声纹动画，支持 `稀疏 / 林间 / 热闹` 三档氛围与一键换一批 12 种新鸟。
- **全屏流畅手势 + 儿童护耳音量上限（75%）**：
  - 左右滑直接切鸟/换一批，上下滑直接调音量（不呼出面板）；轻点屏幕呼出童趣糖果操作栏。
- **可选 BirdNET 在线识鸟后端（`server/`）**：
  - 预留 iPhone 个人热点 + 免费本地 BirdNET HTTP 后端扩展能力，详细见 [使用与调试手册.md](使用与调试手册.md)。

## TF 卡离线资源准备

```bash
python -m venv .venv
# 安装依赖后一键生成 NotoSansSC.ttf + 浙江 666 种鸟类贴纸与杭州 510 种猜鸟标记：
python server/prepare_tf_card.py
```

将生成的 `tf_card_ready/` 目录内的全部文件（`NotoSansSC.ttf`、`OFL.txt`、`birds/`）直接拷贝到 **FAT32** 格式的 TF 卡根目录即可。

## 开源协议与致谢

本项目二次开发自以下优秀开源项目，请遵循上游许可（**CC BY-NC-SA 4.0 非商业使用**）：
- [emwstudio/esp32-perch](https://github.com/emwstudio/esp32-perch)
- [sha5b/Lyrebird](https://github.com/sha5b/Lyrebird)
- [alchaincyf/huashu-bird-sticker](https://github.com/alchaincyf/huashu-bird-sticker)（CC BY 4.0）
- [BirdNET](https://github.com/birdnet-team/BirdNET-Analyzer)
