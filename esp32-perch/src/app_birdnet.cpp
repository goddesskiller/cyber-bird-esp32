#include "app_birdnet.h"

#include <Arduino.h>
#include <stdio.h>

#include "audio.h"
#include "bird_cache.h"
#include "bird_data.h"
#include "bird_detail_ui.h"
#include "birdnet_link.h"
#include "buttons.h"
#include "chorus.h"
#include "chinese_text.h"
#include "click_sound.h"
#include "display.h"
#include "detail_player.h"
#include "live_session.h"
#include "mic_input.h"
#include "transition_audio.h"
#include "galaxy.h"
#include "radar_ui.h"
#include "result_ui.h"
#include "ui.h"

namespace {
AppBirdnetState s_state = RADAR_IDLE;
bool s_buttonDown = false;
uint32_t s_inferStarted = 0;
uint32_t s_recordStarted = 0;
uint32_t s_lastFrame = 0;
uint32_t s_radarFrame = 0;
float s_bestConfidence = 0.0f;
uint8_t s_window = 0;
const char* s_errorDetail = nullptr;
uint16_t s_detailColor = RGB565_WHITE;
bool s_resultHasSynthesis = false;
uint32_t s_detailButtonStarted = 0;
bool s_detailLongHandled = false;
char s_detailError[96] = {0};
LinkResult s_lastResult;
int16_t s_lockX = -1;
int16_t s_lockY = -1;
uint32_t s_lockVisibleAt = 0;
bool s_detailLoading = false;
bool s_detailReplayPending = false;
bool s_transitionStarted = false;
uint32_t s_feedbackUntil = 0;

bool isDetailState(AppBirdnetState state) {
    return state == DETAIL_PREPARING || state == DETAIL_PLAYING || state == DETAIL_PAUSED;
}

RadarPhase radarPhase(AppBirdnetState state) {
    switch (state) {
        case RECORDING: return RadarPhase::REC;
        case UPLOADING: return RadarPhase::AI;
        case INFERRING:
        case DETAIL_PREPARING: return RadarPhase::AI;
        default: return RadarPhase::STBY;
    }
}

void drawRadar() {
    const bool lockVisible = s_lockVisibleAt && millis() >= s_lockVisibleAt;
    RadarState state{radarPhase(s_state), s_window, 5, s_bestConfidence, s_radarFrame, s_errorDetail,
                     s_detailColor, lockVisible ? s_lockX : (int16_t)-1, lockVisible ? s_lockY : (int16_t)-1};
    radarUiDraw(state);
}

void serviceRadar() {
    if (s_detailLoading) return;
    if (s_state == RESULT || s_state == DETAIL_PLAYING || s_state == DETAIL_PAUSED ||
        millis() - s_lastFrame < 100) return;
    s_lastFrame = millis();
    s_radarFrame++;
    drawRadar();
}

void setState(AppBirdnetState state) {
    Serial.printf("app: state %d -> %d\n", (int)s_state, (int)state);
    s_state = state;
    if (state == RADAR_IDLE) {
        s_errorDetail = nullptr;
        s_detailColor = RGB565_WHITE;
    }
    if (state != RESULT && state != DETAIL_PLAYING && state != DETAIL_PAUSED) {
        drawRadar();
    }
}

void showTransientStatus(const char* status) {
    s_errorDetail = status;
    s_feedbackUntil = millis() + 3000;
    setState(SAFE_SILENCE);
}

void drawResult(const LinkResult& result) {
    CacheEntry entry;
    const CacheStatus status = cacheLookup(result.scientificName, result.mapVersion, entry);
    if (status != CACHE_HIT) {
        snprintf(entry.zh, sizeof(entry.zh), "%s", result.englishName);
        snprintf(entry.en, sizeof(entry.en), "%s", result.englishName);
        snprintf(entry.scientific, sizeof(entry.scientific), "%s", result.scientificName);
    }
    entry.speciesIndex = result.speciesIndex;
    const char* uiStatus = nullptr;
    if (result.speciesIndex < 0 || result.speciesIndex >= SPECIES_COUNT) {
        uiStatus = "暂无该鸟合成音";
    }
    else if (result.cacheStatus == 4 || status == CACHE_SD_ERROR) uiStatus = "TF 读写失败 已降级";
    else if (result.cacheStatus == 3) uiStatus = "资料获取失败 已降级";
    else if (status != CACHE_HIT) uiStatus = "资料降级";
    if (s_detailError[0]) uiStatus = s_detailError;
    resultUiDraw(entry, result.confidence, uiStatus);
}

void acceptResult(const LinkResult& result) {
    const uint32_t startedUs = micros();
    Serial.printf("timing: accept result us=%lu detail=%d\n", (unsigned long)startedUs,
                  (int)result.detailStatus);
    if (result.detailStatus != 0) {
        transitionAudioStop();
        s_transitionStarted = false;
    }
    if (result.detailStatus != 0 || !transitionAudioActive()) audioStreamStop();
    if (result.confidence < 0.60f) {
        s_bestConfidence = result.confidence;
        showTransientStatus("LOW CONF");
        return;
    }
    if (result.confidence > s_bestConfidence) s_bestConfidence = result.confidence;
    s_lastResult = result;
    s_resultHasSynthesis = false;
    if (result.detailStatus == 0) {
        setState(DETAIL_PREPARING);
        Serial.printf("timing: detail start call elapsed=%lu us\n",
                      (unsigned long)(micros() - startedUs));
        s_detailLoading = true;
        const bool started = detailPlayerStartLive(result.scientificName, result.mapVersion, result.recipeVersion);
        s_detailLoading = false;
        Serial.printf("timing: detail start return=%d elapsed=%lu us\n", (int)started,
                      (unsigned long)(micros() - startedUs));
        if (started) {
            if (detailPlayerState() == DETAIL_PLAYER_RENDERING) {
                setState(DETAIL_PREPARING);
                return;
            }
            setState(DETAIL_PLAYING);
            linkLog("app: detail playback started");
            return;
        }
        snprintf(s_detailError, sizeof(s_detailError), "%s",
                 detailPlayerError() ? detailPlayerError() : "详情校验失败 已降级");
        detailPlayerStop();
        linkLog(s_detailError);
        linkLog("app: detail package rejected; using legacy result");
    } else if (result.detailStatus == 3) {
        snprintf(s_detailError, sizeof(s_detailError), "详情生成失败 已降级");
    }
    CacheEntry cacheEntry;
    const CacheStatus status = cacheLookup(result.scientificName, result.mapVersion, cacheEntry);
    if (status != CACHE_HIT) {
        radarUiReset();
        setState(RADAR_IDLE);
        return;
    }
    const bool playable = result.speciesIndex >= 0 && result.speciesIndex < SPECIES_COUNT;
    s_resultHasSynthesis = playable;
    if (playable) {
        chorusSetSlot(result.speciesIndex + 1);
        chorusSetMode(MODE_CHORUS);
        galaxySetSpecies(result.speciesIndex);
        audioRestorePlayback();
        audioSetVolume(BIRDNET_RESULT_VOLUME);
        chorusSetEnabled(true);
        audioSetRunning(true);
    } else {
        audioEnterSafeSilence();
        galaxySetSpecies(-1);
    }
    char message[96];
    snprintf(message, sizeof(message), "app: %s index=%ld confidence=%.3f",
             playable ? "solo started" : "playback rejected",
             (long)result.speciesIndex, result.confidence);
    linkLog(message);
    setState(RESULT);
    drawResult(result);
}

void beginManualRecording() {
    s_recordStarted = millis();
    setState(RECORDING);
    linkManualCapture("app: manual record begin", serviceRadar);
}

void chooseRadarLockPoint() {
    for (uint8_t attempt = 0; attempt < 16; attempt++) {
        const int16_t x = 40 + esp_random() % 281;
        const int16_t y = 40 + esp_random() % 281;
        const int32_t dx = x - 180;
        const int32_t dy = y - 180;
        if (dx * dx + dy * dy > 140 * 140) continue;
        s_lockX = x;
        s_lockY = y;
        return;
    }
    const float angle = (esp_random() % 3600) * (3.14159265f / 1800.0f);
    const int16_t radius = 40 + esp_random() % 101;
    s_lockX = 180 + (int16_t)lroundf(radius * cosf(angle));
    s_lockY = 180 + (int16_t)lroundf(radius * sinf(angle));
}

void finishManualRecording() {
    clickSoundPlay();
    if (millis() - s_recordStarted < 3000) {
        linkManualCapture("app: manual record cancel", serviceRadar);
        showTransientStatus("SHORT REC");
        return;
    }
    chooseRadarLockPoint();
    s_lockVisibleAt = millis() + 100;
    s_bestConfidence = 0.75f;
    s_inferStarted = millis();
    setState(UPLOADING);
    linkManualCapture("app: manual record end", serviceRadar);
    while (clickSoundBusy()) {
        clickSoundTick();
        serviceRadar();
        delay(1);
    }
    if (linkHostExternalAudio()) {
        setState(INFERRING);
        return;
    }
    uint8_t* pcm = micWindowBuffer();
    const size_t captured = pcm ? micRecordWindow(MIC_SAMPLE_RATE, MIC_WINDOW_MS,
                                                  pcm, MIC_WINDOW_BYTES, serviceRadar) : 0;
    if (captured != MIC_WINDOW_BYTES || !linkSendPcm(pcm, captured, serviceRadar)) {
        s_errorDetail = "UPLINK ERROR";
        setState(SAFE_SILENCE);
        audioEnterSafeSilence();
        linkLog("app: board PCM upload failed");
    }
}

void startAttempt() {
    transitionAudioStop();
    liveSessionReset();
    s_transitionStarted = false;
    clickSoundPlay();
    if (s_state == UPLOADING || s_state == INFERRING || s_state == DETAIL_PREPARING) linkAbort();
    s_resultHasSynthesis = false;
    s_window = 1;
    s_bestConfidence = 0.0f;
    s_feedbackUntil = 0;
    s_errorDetail = nullptr;
    s_detailError[0] = 0;
    s_detailLongHandled = false;
    s_detailReplayPending = false;
    s_lockX = -1;
    s_lockY = -1;
    s_lockVisibleAt = 0;
    s_errorDetail = "BirdNET";
    s_detailColor = rgb565(255, 224, 64);
    beginManualRecording();
}
}

void appBirdnetSetup() {
    chorusSetEnabled(false);
    audioSetRunning(false);
    audioSetVolume(BIRDNET_RESULT_VOLUME);
    audioEnterSafeSilence();
    linkInit();
    cacheSetProgressCallback(serviceRadar);
    transitionAudioPrepare();
    pinMode(18, INPUT_PULLUP);
    s_buttonDown = digitalRead(18) == LOW;
    Serial.printf("app: GPIO18 initial level=%d\n", digitalRead(18));
    setState(RADAR_IDLE);
}

void exitDetail() {
    transitionAudioStop();
    s_transitionStarted = false;
    s_detailReplayPending = false;
    if (s_state == DETAIL_PREPARING) linkAbort();
    detailPlayerStop();
    liveSessionReset();
    chorusSetEnabled(false);
    audioSetRunning(false);
    audioEnterSafeSilence();
    galaxySetSpecies(-1);
    s_window = 0;
    s_bestConfidence = 0.0f;
    s_feedbackUntil = 0;
    s_errorDetail = nullptr;
    s_lockX = -1;
    s_lockY = -1;
    s_lockVisibleAt = 0;
    radarUiReset();
    setState(RADAR_IDLE);
}

void appBirdnetButton() {
    if (s_state == DETAIL_PLAYING || s_state == DETAIL_PAUSED) {
        if (clickSoundBusy()) s_detailReplayPending = true;
        else detailPlayerPlayNarration();
        return;
    }
    if (s_state == DETAIL_PREPARING) return;
    if (s_state == RESULT) {
        chorusSetEnabled(false);
        audioSetRunning(false);
        audioEnterSafeSilence();
        galaxySetSpecies(-1);
        s_window = 0;
        s_bestConfidence = 0.0f;
        s_errorDetail = nullptr;
        radarUiReset();
        setState(RADAR_IDLE);
        return;
    }
    if (s_state == RECORDING) {
        finishManualRecording();
        return;
    }
    startAttempt();
}

void appBirdnetLoop() {
    const uint32_t loopStarted = millis();
    static uint32_t s_previousLoopStarted = 0;
    if (s_previousLoopStarted && loopStarted - s_previousLoopStarted >= 250) {
        Serial.printf("timing: loop gap=%lu ms state=%d\n",
                      (unsigned long)(loopStarted - s_previousLoopStarted), (int)s_state);
    }
    s_previousLoopStarted = loopStarted;
    clickSoundTick();
    if (s_feedbackUntil && millis() >= s_feedbackUntil) exitDetail();
    if (s_detailReplayPending && !clickSoundBusy()) {
        s_detailReplayPending = false;
        if (s_state == DETAIL_PLAYING || s_state == DETAIL_PAUSED) detailPlayerPlayNarration();
    }
    const bool down = digitalRead(18) == LOW;
    if (isDetailState(s_state)) {
        if (down && !s_buttonDown) {
            s_detailButtonStarted = millis();
            s_detailLongHandled = false;
            clickSoundPlay();
        }
        if (down && s_buttonDown && !s_detailLongHandled &&
            millis() - s_detailButtonStarted >= 1000) {
            s_detailLongHandled = true;
            exitDetail();
        } else if (!down && s_buttonDown && !s_detailLongHandled) {
            appBirdnetButton();
        }
    } else if (down && !s_buttonDown) {
        Serial.printf("timing: GPIO18 falling us=%lu state=%d\n",
                      (unsigned long)micros(), (int)s_state);
        appBirdnetButton();
    }
    s_buttonDown = down;

    chorusTick();
    linkService();
    linkPoll(serviceRadar);
    if (s_state == RADAR_IDLE) chineseTextWarmupStep();
    if (s_state == RADAR_IDLE) birdDetailWarmupStep();
    LinkDetailProgress detailProgress;
    if (linkTakeDetailProgress(detailProgress) &&
        (s_state == INFERRING || s_state == DETAIL_PREPARING)) {
        s_inferStarted = millis();
        Serial.printf("detail: progress phase=%u percent=%u\n",
                      (unsigned)detailProgress.phase, (unsigned)detailProgress.percent);
        if (!s_transitionStarted) {
            s_transitionStarted = transitionAudioPlay();
        }
        if (detailProgress.phase == 0) {
            s_errorDetail = "CACHE";
            s_detailColor = rgb565(255, 224, 64);
        } else if (detailProgress.phase == 1) {
            s_errorDetail = "MiniCPM5";
            s_detailColor = rgb565(255, 224, 64);
        } else if (detailProgress.phase == 2 && detailProgress.percent < 65) {
            s_errorDetail = "VoxCPM2";
            s_detailColor = rgb565(255, 224, 64);
        } else if (detailProgress.phase == 3) {
            s_errorDetail = "ASSETS";
            s_detailColor = rgb565(255, 224, 64);
        } else if (detailProgress.phase == 5 && detailProgress.percent == 50) {
            s_errorDetail = "CACHE HIT";
            s_detailColor = rgb565(190, 230, 205);
        }
        setState(DETAIL_PREPARING);
    }
    if (s_state == RECORDING && millis() - s_recordStarted >= 30000) {
        finishManualRecording();
    }
    if (s_state == UPLOADING && millis() - s_inferStarted >= 250) {
        s_inferStarted = millis();
        setState(INFERRING);
    }
    if (s_state == INFERRING) {
        LinkResult result;
        if (linkTakeResult(result)) {
            acceptResult(result);
        } else if (millis() - s_inferStarted >= 120000) {
            s_errorDetail = "宿主断开或识别超时";
            setState(SAFE_SILENCE);
            audioEnterSafeSilence();
        }
        linkPoll(serviceRadar);
    }
    if (s_state == DETAIL_PREPARING) {
        detailPlayerTick();
        const DetailPlayerState playerState = detailPlayerState();
        if (playerState == DETAIL_PLAYER_WAITING || playerState == DETAIL_PLAYER_PLAYING ||
            playerState == DETAIL_PLAYER_ERROR) {
            setState(DETAIL_PLAYING);
            if (playerState != DETAIL_PLAYER_ERROR) linkLog("app: detail playback started");
        }
        LinkResult result;
        if (linkTakeResult(result)) acceptResult(result);
        linkPoll(serviceRadar);
        if (s_state == DETAIL_PREPARING && millis() - s_inferStarted >= 1200000) {
            s_errorDetail = "详情生成超时";
            detailPlayerStop();
            setState(SAFE_SILENCE);
            audioEnterSafeSilence();
        }
    }
    if (s_state == DETAIL_PLAYING || s_state == DETAIL_PAUSED) {
        detailPlayerTick();
        if (detailPlayerState() == DETAIL_PLAYER_ERROR) {
            snprintf(s_detailError, sizeof(s_detailError), "%s",
                     detailPlayerError() ? detailPlayerError() : "详情播放失败 已降级");
            detailPlayerStop();
            LinkResult fallback = s_lastResult;
            fallback.detailStatus = 3;
            acceptResult(fallback);
        }
    }
    if (s_state == RESULT && s_resultHasSynthesis && millis() - s_lastFrame >= 40) {
        s_lastFrame = millis();
        galaxyFrame();
    } else if (s_state != RESULT) {
        serviceRadar();
    }
    const uint32_t loopElapsed = millis() - loopStarted;
    static uint32_t s_lastSlowLoopLog = 0;
    if (loopElapsed >= 250 && loopStarted - s_lastSlowLoopLog >= 1000) {
        s_lastSlowLoopLog = loopStarted;
        Serial.printf("timing: loop body=%lu ms state=%d\n",
                      (unsigned long)loopElapsed, (int)s_state);
    }
    delay(1);
}
