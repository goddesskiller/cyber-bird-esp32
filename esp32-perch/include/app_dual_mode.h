#pragma once

// 赛博鸟叫双模式应用：
//   - 未连接 iPhone 热点：离线模式（Lyrebird 2423 种鸟叫合成器 + TF 卡鸟类贴纸图鉴）
//   - 已连接 iPhone 热点：支持随时进入小鸟雷达（板载 ES7210 录音 + BirdNET HTTP 识鸟 + 自动缓存贴纸 + 合成回放）
void appDualModeSetup();
void appDualModeLoop();
