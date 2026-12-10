#pragma once

// ============================================================================
// 赛博鸟叫（PERCH 双模式版）用户配置文件
// 使用前只需修改下方 3 项，然后编译烧录即可：
//   1. USER_WIFI_SSID      : 你的 iPhone 个人热点名称（或家里 Wi-Fi 名称）
//   2. USER_WIFI_PASSWORD  : 热点密码
//   3. USER_BIRDNET_API_URL: BirdNET 后端服务地址（末尾不要加斜杠 /）
//
// 提示：也可以不改此文件，在编译前通过环境变量 PERCH_WIFI_SSID /
//       PERCH_WIFI_PASSWORD / PERCH_API_URL 覆盖。
// ============================================================================

#ifndef PERCH_WIFI_SSID
#define PERCH_WIFI_SSID ""
#endif

#ifndef PERCH_WIFI_PASSWORD
#define PERCH_WIFI_PASSWORD ""
#endif

#ifndef PERCH_API_URL
#define PERCH_API_URL ""
#endif

// 默认值（当未设置环境变量时使用，可直接在这里填入你的信息）
static constexpr const char* USER_DEFAULT_WIFI_SSID = "My_iPhone";
static constexpr const char* USER_DEFAULT_WIFI_PASSWORD = "your_hotspot_password";
static constexpr const char* USER_DEFAULT_API_URL = "http://192.168.1.100:8000";

// 录音与识别参数
static constexpr uint32_t USER_RECORD_MS = 3000;          // 录音时长（毫秒），与 BirdNET 3 秒窗一致
static constexpr float USER_CONFIDENCE_MIN = 0.30f;       // 最低置信度阈值（0.0 ~ 1.0）
static constexpr uint32_t USER_HTTP_TIMEOUT_MS = 20000;   // HTTP 识别请求超时（毫秒）

// 离线图鉴自动随机轮播间隔（毫秒，默认 18000 = 每 18 秒自动随机切一只浙江鸟并唱歌）
static constexpr uint32_t USER_AUTO_ROTATE_MS = 18000;

// 儿童护耳音量限制（默认 0.50，上限 0.75，避免高频鸟叫凑近耳朵刺耳）
static constexpr float USER_DEFAULT_VOLUME = 0.50f;
static constexpr float USER_MAX_VOLUME = 0.75f;

// species-map.json 校验版本（与 assets/species-map.json 保持一致，勿修改）
static constexpr const char* PERCH_MAP_VERSION =
    "866c3d3012dc83f8322d26ae5b60df703be6c61af36744fe3564f42b536b98c3";

inline const char* perchWifiSsid() {
    return PERCH_WIFI_SSID[0] ? PERCH_WIFI_SSID : USER_DEFAULT_WIFI_SSID;
}

inline const char* perchWifiPassword() {
    return PERCH_WIFI_PASSWORD[0] ? PERCH_WIFI_PASSWORD : USER_DEFAULT_WIFI_PASSWORD;
}

inline const char* perchApiUrl() {
    return PERCH_API_URL[0] ? PERCH_API_URL : USER_DEFAULT_API_URL;
}
