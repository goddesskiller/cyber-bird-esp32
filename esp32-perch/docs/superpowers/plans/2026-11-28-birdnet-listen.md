# BirdNET Listening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a MacBook-assisted BirdNET listening mode while preserving the existing synthesizer and releasing the current firmware as v1.0.0.

**Architecture:** ESP32 records and renders; MacBook runs BirdNET V2.4.0, maps species, downloads one sticker and generates compact metadata. USB transactions move PCM and files, TF stores paired cache, a state machine controls shared audio clocks and two pages.

**Tech Stack:** C++17 / Arduino-ESP32 3.3.11 / PlatformIO, Python 3.11–3.13, BirdNET Analyzer V2.4.0, SdFat, FreeType, host C++ tests.

**Spec:** `docs/superpowers/specs/2026-11-28-birdnet-listen-design.md`

## Global Constraints

- Keep `v1.0.0` and its binaries immutable; develop only on `feature/birdnet-listen`.
- No full on-device BirdNET, no Wi-Fi audio stream, no whole sticker repository download.
- BirdNET uses V2.4.0, sigmoid scores, 3-second windows, 0.60 initial threshold, at most five windows.
- Result volume is `audioSetVolume(0.5f)` with `CODEC_VOLUME=85`; recording and inference are silent.
- Start in radar mode, never auto-start the legacy chorus, and disable legacy volume gestures and pause-timeout logic during identification.
- `speciesIndex` is signed 32-bit; unknown synthesis is `-1`, never substitute another bird.
- Every PCM/file transaction is versioned, bounded, CRC-checked and abort-safe.
- Metadata missing or unlicensed for reuse is shown as `暂无资料`, never invented.
- Do not mix old and new sticker/meta files or audio clock states.

## Review Focus

- Shared I2S clock: 48 kHz recording must always return to 22.05 kHz playback or safe silence, including aborts.
- Corrupt, duplicate, truncated or out-of-order USB frames: reject without corrupting the accepted transaction.
- TF full/removal/write failure and stale cache: distinguish from “not recognized” and never display a mismatched pair.
- Long Chinese/English text and missing glyphs: degrade within fixed rectangles, never silently overlap or disappear.
- Unsupported BirdNET result: show data when available but do not synthesize a different species.

---

### Task 0: Freeze v1.0.0

**Files:**
- Create: `docs/releases/v1.0.0.md`
- Modify: none

**Interfaces:**
- Produces: immutable tag `v1.0.0`, branch `release/v1.x`, release SHA256 record.

- [ ] **Step 1: Verify the exact stable commit and clean tree**

Run: `git rev-parse HEAD && git status --short`
Expected: HEAD is `808a0a5ae4e94ca00103f58019d4dd6e29e8c514`; no untracked product changes except this plan/design if already committed separately.

- [ ] **Step 2: Create the tag and hotfix branch**

Run:

```bash
git tag -a v1.0.0 808a0a5ae4e94ca00103f58019d4dd6e29e8c514 -m "Waveshare AMOLED Chinese stable release"
git branch release/v1.x v1.0.0
git push origin v1.0.0 release/v1.x
```

- [ ] **Step 3: Build from the clean tag and record hashes**

Run: `git worktree add /tmp/esp32-perch-v1 v1.0.0 && cd /tmp/esp32-perch-v1 && ./scripts/build-firmware.sh`
Expected: build succeeds. Record firmware SHA256 and source commit in `docs/releases/v1.0.0.md`; copy release artifacts from the tagged build, not the feature worktree.

- [ ] **Step 4: Publish and verify the release**

Run: `gh release create v1.0.0 --title "esp32-perch v1.0.0" --notes-file docs/releases/v1.0.0.md <firmware-and-demo-files>`
Expected: `gh release view v1.0.0` lists the immutable firmware and demo.

- [ ] **Step 5: Commit only the release notes in the feature branch**

```bash
git add docs/releases/v1.0.0.md docs/superpowers/plans/2026-11-28-birdnet-listen.md
git commit -m "Document v1.0.0 release and BirdNET implementation plan"
```

### Task 1: Generate a versioned BirdNET-to-synth map

**Files:**
- Create: `tools/generate_species_map.py`
- Create: `tools/verify_species_map.py`
- Create: `assets/species-map.json`

**Interfaces:**
- Consumes: `include/bird_data.h` species order and `syl_<scientific>` symbols.
- Produces: JSON `{formatVersion, sourceCommit, count, sha256, entries:[{scientificName, speciesIndex}]}`; `mapVersion == sha256`.

- [ ] **Step 1: Write failing map assertions**

`verify_species_map.py` asserts 2423 unique indices in `[0,2422]`, unique normalized scientific names, and `Zosterops simplex == 114`. It also rejects split/lump automatic mappings.

- [ ] **Step 2: Run the assertions and confirm failure**

Run: `python3 tools/verify_species_map.py`
Expected: FAIL because `assets/species-map.json` does not exist.

- [ ] **Step 3: Implement deterministic generation**

Parse the same species block used by `verify_bird_names.py`; normalize names to lowercase space-separated scientific names. Include source commit, entry count and SHA256 over canonical JSON entries. Do not include any split/lump synonym.

- [ ] **Step 4: Regenerate and verify**

Run: `python3 tools/generate_species_map.py && python3 tools/verify_species_map.py && python3 tools/verify_bird_names.py`
Expected: all pass; `Zosterops simplex` remains 114.

- [ ] **Step 5: Commit**

```bash
git add tools/generate_species_map.py tools/verify_species_map.py assets/species-map.json
git commit -m "Add versioned BirdNET species mapping"
```

### Task 2: Implement the host protocol codec

**Files:**
- Create: `tools/birdnet_protocol.py`
- Create: `tools/verify_birdnet_protocol.py`

**Interfaces:**
- Produces: `pack_frame(type, transaction, sequence, payload, flags=0) -> bytes`; `FrameReader.feed(data) -> list[Frame]`; `Frame(type, transaction, sequence, flags, payload)`; CRC-32/ISO-HDLC.
- Limits: version 1, payload ≤ 65536, path ≤ 128, text ≤ 2048, data chunks start at 2048.

- [ ] **Step 1: Write failing codec tests**

Cover round-trip, one-byte fragmentation, concatenated frames, bad magic/version/CRC/length, duplicate sequence, out-of-order sequence, and recovery after garbage. Verify `ACK` contains transaction, original type, sequence, byte offset and error code.

- [ ] **Step 2: Run tests and confirm failure**

Run: `python3 tools/verify_birdnet_protocol.py`
Expected: FAIL because the module is missing.

- [ ] **Step 3: Implement bounded frames and stop-and-wait bookkeeping**

Use only Python stdlib. `FrameReader` discards damaged data until the next valid magic, never allocates from an unchecked length, and never appends duplicate chunks. Define message directions and abort behavior from the spec.

- [ ] **Step 4: Run the codec tests**

Run: `python3 tools/verify_birdnet_protocol.py`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add tools/birdnet_protocol.py tools/verify_birdnet_protocol.py
git commit -m "Add bounded BirdNET USB protocol codec"
```

### Task 3: Build the offline MacBook resource pipeline

**Files:**
- Create: `tools/birdnet_bridge.py`
- Create: `tools/verify_birdnet_bridge.py`
- Create: `docs/birdnet-protocol.md`
- Modify: `README.md`

**Interfaces:**
- Consumes: Task 1 map and Task 2 codec.
- Produces: `recognize_pcm(pcm: bytes) -> Recognition`; `Recognition(scientific_name, english_name, confidence, species_index, map_version)`; `make_cache(scientific_name) -> {sticker.rgb565, meta.txt}`.
- Metadata includes `formatVersion=1`, `mapVersion`, `stickerCrc`, `length`, `mass`, `months`, `places`, `recordCutoff`, `recordBasis`, source and credit fields.

- [ ] **Step 1: Write failing resource tests**

Use local fixtures, no network. Assert Swinhoe output: `暗绿绣眼鸟`, `Zosterops simplex`, `Swinhoe, 1861`, `speciesIndex=114`, `length=约11厘米`, `mass=约11克`, April/October–December, China/United States/Singapore, and a 224×224 RGB565 buffer of exactly 100352 bytes. Add missing-length, missing-sticker and unknown-species cases.

- [ ] **Step 2: Run resource tests and confirm failure**

Run: `python3 tools/verify_birdnet_bridge.py`
Expected: FAIL because the bridge is missing.

- [ ] **Step 3: Implement offline recognition and conversion**

Pin BirdNET Analyzer V2.4.0 and model/label hashes. Use sigmoid conversion. Use pinned sticker/species snapshots and explicit source credits. Do not fetch months/places when their reuse terms are unresolved. Parse PCM only at 48 kHz/16-bit mono and 288000 bytes per window.

- [ ] **Step 4: Run resource tests**

Run: `python3 tools/verify_birdnet_bridge.py`
Expected: all pass, including no-substitution and missing-data fallbacks.

- [ ] **Step 5: Run one real offline BirdNET smoke test**

Run: `python3 tools/birdnet_bridge.py --self-test <real-bird.wav>`
Expected: prints a reproducible top-1 scientific name and sigmoid confidence; no online fallback.

- [ ] **Step 6: Document dependencies and commit**

```bash
git add tools/birdnet_bridge.py tools/verify_birdnet_bridge.py docs/birdnet-protocol.md README.md
git commit -m "Add offline BirdNET resource bridge"
```

### Task 4: Verify microphone capture and shared clock switching on hardware

**Files:**
- Create: `include/mic_input.h`
- Create: `src/mic_input.cpp`
- Modify: `include/board_config.h`
- Modify: `src/audio_es8311.cpp`
- Modify: `include/audio.h`
- Create: `tools/verify_audio_clock.py`

**Interfaces:**
- Produces: `micRecordWindow(uint32_t sampleRate, uint32_t ms, uint8_t* out, size_t capacity) -> size_t` (PCM bytes or 0 on failure); `audioEnterSafeSilence() -> void`; `audioRestorePlayback() -> bool`.
- `micRecordWindow(48000, 3000, out, 288000)` returns exactly 288000.

- [ ] **Step 1: Write failing host checks**

Check that pin definitions include ES7210 DIN=10, shared MCLK=42/BCLK=9/LRCK=45, and that every recording error, abort and retry path calls safe silence before playback restoration. Check that volume remains 0.5 and codec volume remains 85.

- [ ] **Step 2: Run host checks and confirm failure**

Run: `python3 tools/verify_audio_clock.py`
Expected: FAIL because ES7210 and state transitions are absent.

- [ ] **Step 3: Implement recording and clock restoration**

Determine native slot/channel/gain/warm-up from the official ES7210 example. Allocate the 288000-byte buffer once in PSRAM. Stop synth/PA before changing clocks; restore 22.05 kHz or safe silence on every exit.

- [ ] **Step 4: Run host checks and firmware build**

Run: `python3 tools/verify_audio_clock.py && ./scripts/build-firmware.sh`
Expected: all checks and build pass.

- [ ] **Step 5: Validate real capture on the board**

Flash the test path, record one 3-second window, export a WAV, listen for intelligible audio, then verify a matched solo at 50%. Abort and retry once.
Expected: valid waveform, correct playback, no stale-clock silence or burst.

- [ ] **Step 6: Commit**

```bash
git add include/mic_input.h src/mic_input.cpp include/board_config.h src/audio_es8311.cpp include/audio.h tools/verify_audio_clock.py
git commit -m "Add ES7210 recording with safe audio clock switching"
```

### Task 5: Implement device USB and TF transactions

**Files:**
- Create: `include/birdnet_link.h`
- Create: `src/birdnet_link.cpp`
- Create: `include/bird_cache.h`
- Create: `src/bird_cache.cpp`
- Create: `tools/verify_birdnet_link.py`
- Create: `tools/verify_bird_cache.py`

**Interfaces:**
- Consumes: Task 2 message layout and Task 3 metadata.
- Produces: `linkSendPcm(const uint8_t* data, size_t len) -> bool`; `linkPoll() -> void`; `cacheLookup(scientificName, mapVersion) -> CacheStatus`; `CacheEntry{zh,en,scientific,authority,length,mass,months,places,speciesIndex,stickerCrc}`.

- [ ] **Step 1: Write failing device/cache tests**

Test bounded parsing, ACK offsets, duplicate chunks, abort/reconnect, safe path allowlist, write-sync-close-re-read CRC, meta-last pairing, stale `mapVersion`, cache hits, SD full/removal, and concurrent SdFs access.

- [ ] **Step 2: Run tests and confirm failure**

Run: `python3 tools/verify_birdnet_link.py && python3 tools/verify_bird_cache.py`
Expected: FAIL because the modules are missing.

- [ ] **Step 3: Implement bounded device I/O and paired cache**

Stop-wait with NACK offsets. Only fixed files under `/birds/<safe-name>/`. Commit meta last with `stickerCrc` and `formatVersion`; query before transfer. Serialize all SdFs operations with the existing font stream.

- [ ] **Step 4: Run device tests and build**

Run: both verifiers and `./scripts/build-firmware.sh`
Expected: all pass; no unbounded payload allocation or mixed cache.

- [ ] **Step 5: Commit**

```bash
git add include/birdnet_link.h src/birdnet_link.cpp include/bird_cache.h src/bird_cache.cpp tools/verify_birdnet_link.py tools/verify_bird_cache.py
git commit -m "Add reliable USB file transactions and paired TF cache"
```

### Task 6: Complete the minimal end-to-end identification flow

**Files:**
- Create: `include/app_birdnet.h`
- Create: `src/app_birdnet.cpp`
- Modify: `src/main.cpp`
- Modify: `src/galaxy.cpp`
- Modify: `include/galaxy.h`

**Interfaces:**
- Consumes: Tasks 1–5.
- Produces: `appBirdnetSetup() -> void`; `appBirdnetLoop() -> void`; `appBirdnetButton() -> void`; states `RADAR_IDLE, RECORDING, UPLOADING, INFERRING, RESULT, SAFE_SILENCE`.

- [ ] **Step 1: Write failing application-state tests**

Verify startup does not auto-play chorus, GPIO18 transitions, inference silence, successful result restores 22.05 kHz and 50% solo, unknown species does not play, and any abort returns to safe silence. Verify legacy volume gestures and 60-second pause logic cannot fire during identification.

- [ ] **Step 2: Run state tests and confirm failure**

Run: `python3 tools/verify_app_birdnet.py`
Expected: FAIL because the app state machine is missing.

- [ ] **Step 3: Implement one-window flow**

One recording → one inference → one cache → one correct solo. Keep retries and the full radar animation out of this task. Add single-species galaxy selection.

- [ ] **Step 4: Run state tests and build**

Run: `python3 tools/verify_app_birdnet.py && ./scripts/build-firmware.sh`
Expected: all pass.

- [ ] **Step 5: Validate one complete hardware flow**

Use one real bird sample and one unknown species. Confirm PCM, BirdNET result, sticker/meta, species index and solo. Confirm no sound during recording.

- [ ] **Step 6: Commit**

```bash
git add include/app_birdnet.h src/app_birdnet.cpp src/main.cpp src/galaxy.cpp include/galaxy.h tools/verify_app_birdnet.py
git commit -m "Complete one-window BirdNET identification flow"
```

### Task 7: Add radar and result pages

**Files:**
- Create: `include/radar_ui.h`
- Create: `src/radar_ui.cpp`
- Create: `include/result_ui.h`
- Create: `src/result_ui.cpp`
- Create: `tools/verify_birdnet_ui.py`
- Modify: `src/app_birdnet.cpp`

**Interfaces:**
- Produces: `radarUiDraw(const RadarState&) -> void`; `resultUiDraw(const CacheEntry&, float confidence) -> void`.

- [ ] **Step 1: Write failing layout tests**

Check 144px header, 224×224 panels, no bottom buttons, left/right field rectangles, long names, missing data, no-synthesis state and visible attribution. Ensure no text API failure is silent.

- [ ] **Step 2: Run layout tests and confirm failure**

Run: `python3 tools/verify_birdnet_ui.py`
Expected: FAIL because pages are missing.

- [ ] **Step 3: Implement bounded text and pages**

Implement measured shrink/wrap/ellipsis with minimum font sizes and caller-visible fallbacks. Reuse radar concepts, not plane-specific labels. Draw one sticker and one single-species animation; include confidence and credit.

- [ ] **Step 4: Run layout tests and build**

Run: `python3 tools/verify_birdnet_ui.py && ./scripts/build-firmware.sh`
Expected: all pass.

- [ ] **Step 5: Inspect hardware pages**

Verify Swinhoe, a long scientific name, missing metadata and no-synthesis cases. No overlap, clipped panel or silent missing text.

- [ ] **Step 6: Commit**

```bash
git add include/radar_ui.h src/radar_ui.cpp include/result_ui.h src/result_ui.cpp tools/verify_birdnet_ui.py src/app_birdnet.cpp
git commit -m "Add BirdNET radar and result pages"
```

### Task 8: Add retries, resilience and release documentation

**Files:**
- Modify: `src/app_birdnet.cpp`
- Modify: `README.md`
- Modify: `docs/birdnet-protocol.md`
- Create: `docs/birdnet-validation.md`

**Interfaces:**
- Produces: at most five windows, independent stage timeouts, complete error states and user-facing setup instructions.

- [ ] **Step 1: Write failing retry/resilience tests**

Cover five failures then stop, host disconnect, cache miss while offline, TF removal, no-synthesis, and twenty repeated attempts without unbounded allocation.

- [ ] **Step 2: Run tests and confirm failure**

Run: `python3 tools/verify_app_birdnet.py`
Expected: FAIL because retry caps and offline degradation are incomplete.

- [ ] **Step 3: Implement bounded retries and final degradation**

Preserve the 0.60 threshold and 15 seconds of total recording. Report separate recognition, transport, inference, resource and TF failures. No automatic LRU in v1.

- [ ] **Step 4: Run the complete regression suite**

Run: all `tools/verify_*.py`, `./scripts/build-firmware.sh`, and `cd web && npm run check && npm run build`.
Expected: all pass, including all 12724 syllables and 2423 Chinese names.

- [ ] **Step 5: Perform the 20-attempt hardware validation**

Record observed BirdNET outcomes for real and synthetic audio, USB/TF errors, playback restoration and UI stability. Document exact results and unresolved recognition limits.

- [ ] **Step 6: Commit and publish the feature**

```bash
git add src/app_birdnet.cpp README.md docs/birdnet-protocol.md docs/birdnet-validation.md
git commit -m "Harden BirdNET retries and document validation"
```

## Self-Review

- Spec coverage: every design stage has a corresponding task; UI is deliberately after one working end-to-end flow.
- Type consistency: `speciesIndex:int32`, `mapVersion:sha256`, 224×224/100352-byte sticker and 288000-byte PCM are consistent throughout.
- Test strategy: host tests cover contracts; real hardware tests cover only what cannot be proven on host.
- No task changes v1.0.0 or adds full on-device BirdNET, Wi-Fi streaming, volume gestures or automatic data substitution.
