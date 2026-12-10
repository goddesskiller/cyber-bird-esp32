#!/usr/bin/env python3
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
failures = []


def require(condition, message):
    if not condition:
        failures.append(message)


def read(path):
    file = ROOT / path
    if not file.exists():
        failures.append(f"missing {path}")
        return ""
    return file.read_text(encoding="utf-8")


def body(source, signature):
    start = source.find(signature)
    if start < 0:
        return ""
    opening = source.find("{", start + len(signature))
    if opening < 0:
        return ""
    depth = 0
    for index in range(opening, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[opening + 1:index]
    return ""


header = read("include/bird_cache.h")
source = read("src/bird_cache.cpp")
for field in ("zh", "en", "scientific", "matchScientific", "authority", "authorityYear",
              "speciesIndex", "stickerCrc", "mapVersion"):
    require(field in header, f"CacheEntry lacks {field}")
for status in ("CACHE_HIT", "CACHE_MISS", "CACHE_STALE", "CACHE_CORRUPT", "CACHE_SD_ERROR"):
    require(status in header, f"missing cache status {status}")
for function in ("cacheLookup", "cacheWriterBegin", "cacheWriterWrite", "cacheWriterFinish",
                 "cacheWriterAbort", "crc32File", "validScientific", "sdLock", "sdUnlock"):
    require(function in source, f"cache lacks {function}")
require("malloc" not in source and "new " not in source,
        "cache parser must use bounded storage, not dynamic allocation")
require("100352" in header or "100352" in source, "sticker size must be exactly 100352 bytes")
require("formatVersion" in source and "mapVersion" in source and "stickerCrc" in source,
        "cache pairing requires format/map/sticker CRC")
set_meta = body(source, "void setMetaField")
require('!strcmp(value, "3")' in body(source, "bool parseMeta"),
        "identity cache must explicitly reject the old format and accept formatVersion=3")
require('!strcmp(key, "authorityYear")' in set_meta,
        "identity parser must retain the naming year separately")
for removed in ("length", "mass", "months", "places", "recordCutoff", "recordBasis",
                "capturedAt", "dataCredit"):
    require(f'!strcmp(key, "{removed}")' not in set_meta,
            f"identity parser must ignore obsolete descriptive field {removed}")
require("s_writer.sync" in source, "cache write must sync before close")
require("crc32File" in body(source, "bool cacheWriterFinish"),
        "finish must re-read and verify CRC")
require("validatePair" in body(source, "CacheStatus cacheLookup"),
        "lookup must validate the sticker/meta pair")
require("CACHE_STALE" in body(source, "CacheStatus cacheLookup"),
        "lookup must reject stale mapVersion")
require("scientificMatches(entry.scientific, scientificName)" in body(source, "CacheStatus cacheLookup"),
        "cache lookup must treat safe underscores and display spaces as the same scientific name")
lookup = body(source, "CacheStatus cacheLookup")
require("scientificPathName(scientificName, safeName, sizeof(safeName))" in lookup,
        "display scientific names must be converted to safe TF path names before validation")
require("makePath(metaPath, sizeof(metaPath), safeName" in lookup
        and "makePath(stickerPath, sizeof(stickerPath), safeName" in lookup,
        "cache files must be looked up by their normalized TF paths")
require("validatePair(safeName, entry)" in lookup,
        "pair validation must use the normalized TF path")
require("matchScientific" in lookup,
        "cache lookup must validate the original BirdNET cache key separately from the display name")
for field in ("entry.zh", "entry.scientific", "entry.authority"):
    require(field in lookup, f"cache lookup must reject incomplete display data: {field}")
require("entry.speciesIndex < -1" in lookup,
        "cache lookup must allow complete no-synthesis entries at -1 and reject invalid lower indices")
require("暂无资料" in lookup, "cache lookup must reject placeholder text instead of displaying it")
require("replaceWithBackup" in body(source, "bool cacheWriterFinish"),
        "finish must commit with backup-protected rename")
require("meta.part" in source and "sticker.part" in source,
        "cache must use temporary files and commit meta last")
for kind in ("CACHE_FILE_MAP", "CACHE_FILE_NARRATION", "CACHE_FILE_CALL",
             "CACHE_FILE_PACKAGE", "CACHE_FILE_DETAIL", "CACHE_FILE_DETAIL_STICKER",
             "CACHE_FILE_VISUAL", "CACHE_FILE_WORLD", "CACHE_FILE_CALL_PACKAGE",
             "CACHE_FILE_MONTHLY", "CACHE_FILE_PROFILE", "CACHE_FILE_SCAN_VIDEO",
             "CACHE_FILE_INFER_VIDEO", "CACHE_FILE_CLICK_SOUND", "CACHE_FILE_TOWER_TRANSITION"):
    require(kind in header, f"missing detail file kind {kind}")
require("DetailCacheEntry" in header and "directory[112]" in header
        and "recordingVersion[17]" in header and "narrationFrames" in header and "callFrames" in header,
        "detail entry must expose static and recording versions and independent frame counts")
for function in ("cacheLookupDetail", "cacheLookupCall", "cacheLookupWorld"):
    require(function in header and function in source, f"missing {function}")
require(source.count('manifestUint(packagePath, "channels") < 1 || manifestUint(packagePath, "channels") > 2') >= 2,
        "narration manifest validation must accept mono/stereo and reject other channel counts")
require("cacheWriterBegin(uint8_t kind, const char* scientificName, const char* recipeVersion" in header,
        "cache writer must accept the recipe version without changing old call semantics")
for token in ("packages/%s", "package.txt", "call.txt", "detail.txt", "packageCrc",
              "callPackageCrc", "world.rgb565", "calls/.staging"):
    require(token in source, f"independent package validation lacks {token}")
detail_lookup = body(source, "CacheStatus cacheLookupDetail")
for token in ("mapVersion", "recipeVersion", "CACHE_STALE", "CACHE_MISS"):
    require(token in detail_lookup, f"detail lookup lacks {token}")
call_lookup = body(source, "CacheStatus cacheLookupCall")
for token in ("recordingVersion", "CACHE_STALE", "CACHE_MISS"):
    require(token in call_lookup, f"call lookup lacks {token}")
detail_validation = body(source, "bool validateRootPointer")
for token in ("formatVersion", "packageCrc", "callPackageCrc", "crc32File", "validateCallManifest"):
    require(token in detail_validation, f"root pointer validation lacks {token}")
require("manifestScientificMatches" in detail_validation,
        "root pointer must accept the original BirdNET alias separately from the canonical name")
for signature in ("bool validatePackageManifest", "bool validateCallManifest"):
    require("manifestScientificMatches" in body(source, signature),
            f"{signature} must use the same alias-aware rule")
finish = body(source, "bool cacheWriterFinish")
require("s_writerKind == CACHE_FILE_PACKAGE" in finish,
        "static package manifest must validate map/sticker/narration before commit")
require("s_writerKind == CACHE_FILE_CALL_PACKAGE" in finish,
        "call manifest must validate call/visual before moving out of staging")
require("s_writerKind == CACHE_FILE_DETAIL" in finish,
        "root pointer must be the final commit after static and call validation")
package_finish = body(finish, "if (ok && s_writerKind == CACHE_FILE_PACKAGE)")
require('manifestEquals(s_partPath, "formatVersion", "2")' in package_finish and
        "validateV12Package" in package_finish and "validatePackageManifest" in package_finish,
        "package writer must dispatch V2 to V2 validation and retain V1")
detail_finish = body(finish, "if (ok && s_writerKind == CACHE_FILE_DETAIL)")
require('manifestEquals(s_partPath, "formatVersion", "2")' in detail_finish and
        "validateV12RootPointer" in detail_finish and "validateRootPointer" in detail_finish,
        "root writer must dispatch V2 to V2 validation and retain V1")
require("validRecipeVersion" in source and "PRTE" in source and "184320" in header,
        "route, recording and shared-world bounds must be explicit")
require("publishCallDirectory" in source,
        "call packages must be published as complete directories rather than deleting files one by one")
publish = body(source, "bool publishCallDirectory")
for token in ("stagingCall", "backupDirectory", "s_sdfat.rename(s_partPath, stagingCall)",
              "s_sdfat.rename(finalDirectory, backupDirectory)",
              "s_sdfat.rename(stagingDirectory, finalDirectory)"):
    require(token in publish, f"call directory publication lacks {token}")
require("recoverCallDirectory" in body(source, "bool validateCallManifest"),
        "call validation must recover the previous complete directory after an interrupted swap")
require("replaceWithBackup" in source and "recoverWithBackup" in source,
        "generic file replacement needs backup and recovery")
replace = body(source, "bool replaceWithBackup")
for token in ("backupPath", "s_sdfat.rename(s_finalPath, backupPath)",
              "s_sdfat.rename(s_partPath, s_finalPath)"):
    require(token in replace, f"atomic replacement lacks {token}")
require("recoverWithBackup(pointerPath)" in detail_lookup and
        "recoverWithBackup(pointerPath)" in call_lookup,
        "root lookup must restore an interrupted replacement before checking existence")
require("recoverWithBackup(path)" in body(source, "bool crc32File"),
        "resource CRC reads must recover a previous file before opening")
require("recoverWithBackup(path)" in body(source, "bool readMetaValue"),
        "manifest reads must recover a previous file before opening")
meta_reader = body(source, "bool readMetaValue")
require("s_readMetaLine" in meta_reader and "CACHE_DETAIL_PROFILE_MAX" in meta_reader,
        "profile narration lines must be bounded by the V1.2 profile maximum, not 256 bytes")
require("char line[256]" not in meta_reader, "long UTF-8 narration must not hit the old 256-byte line limit")
require("cacheWriterActive" in read("include/bird_cache.h"),
        "cache clients must be able to query an active write")
for token in ("validateV12Package", "validateV12RootPointer", "cacheLookupMedia",
              "profile.txt", "click.wav", "tower.wav", "formatVersion"):
    require(token in source, f"V1.2 cache lacks {token}")
v12_validation = body(source, "bool validateV12Package")
require('"monthly"' not in v12_validation and "validateMonthlyFile" not in v12_validation,
        "AI map packages must not require monthly observation data")
require('"sticker", "map", "profile", "narration"' in v12_validation,
        "AI package validation must cover sticker/map/profile/narration")
require("validateMapFile(packagePath, name, recipe, records)" in v12_validation,
        "firmware must reject recordCount values that differ from PRTE nodes")
route_validation = body(source, "bool validateMapFile")
for token in ("expectedCount", "ROUTE_ORIGIN", "ROUTE_STOPOVER", "ROUTE_TOWER", "ROUTE_DESTINATION"):
    require(token in route_validation, f"route validation lacks {token}")
require('dataSource", "MiniCPM5-15B-A2.5B"' in v12_validation,
        "AI package validation must pin the MiniCPM data source")
profile_validation = body(source, "bool validateProfileFile")
require("char value[1024]" in profile_validation,
        "valid 160-character Chinese tower narration must not hit a 256-byte read limit")
require("AI参考，非观测轨迹" in profile_validation,
        "profile validation must reject observation-style or missing AI provenance")
for field in ("origin", "destination", "tower", "migrationWindow", "distanceText", "seasonalStatus", "movement"):
    require(f'"{field}"' in profile_validation, f"profile validation lacks {field}")
require('structureVersion", "migration-tower-1"' in v12_validation,
        "old map-tower packages must not validate as migration routes")
require("MEDIA_QUERY" in read("include/birdnet_link.h"), "missing MEDIA_QUERY in device protocol")

lookup = body(source, "CacheStatus cacheLookup")
for token in ("s_lookupMemoValid", "s_lookupMemoName", "s_lookupMemoMap", "s_lookupMemoEntry"):
    require(token in lookup, f"base lookup memo lacks {token}")
require(0 <= lookup.find("if (s_lookupMemoValid") < lookup.find("recoverWithBackup"),
        "an exact base-cache memo hit must precede file recovery and CRC")
detail_lookup = body(source, "CacheStatus cacheLookupDetail")
for token in ("s_detailMemoValid", "s_detailMemoName", "s_detailMemoMap",
              "s_detailMemoRecipe", "s_detailMemoEntry"):
    require(token in detail_lookup, f"detail lookup memo lacks {token}")
require(0 <= detail_lookup.find("if (s_detailMemoValid") < detail_lookup.find("recoverWithBackup"),
        "an exact detail memo hit must precede full package validation")
for function, lookup, memo, flag in (("base", lookup, "s_lookupMemoName", "s_lookupMemoValid"),
                                     ("detail", detail_lookup, "s_detailMemoName", "s_detailMemoValid")):
    require(0 <= lookup.find("scientificPathName(scientificName") < lookup.find("if (" + flag),
            f"{function} lookup must normalize the scientific name before its memo check")
    require(f"!strcmp({memo}, safeName)" in lookup,
            f"{function} memo must compare the normalized name, not raw spaces/underscores")
    require(f'snprintf({memo}, sizeof({memo}), "%s", safeName);' in lookup,
            f"{function} memo must store the normalized name for later host/detail callers")
world_lookup = body(source, "CacheStatus cacheLookupWorld")
for token in ("s_worldMemoValid", "s_worldMemoCrc"):
    require(token in world_lookup, f"world lookup memo lacks {token}")
require(0 <= world_lookup.find("if (s_worldMemoValid") < world_lookup.find("recoverWithBackup"),
        "an exact world memo hit must precede file recovery and CRC")
writer_begin = body(source, "bool cacheWriterBegin")
require("invalidateLookupMemos();" in writer_begin,
        "every writer begin must invalidate all lookup memos")
require(writer_begin.find("invalidateLookupMemos();") < writer_begin.find("removePart();"),
        "memo invalidation must happen before a new write can alter cache files")
directory_setup = writer_begin[writer_begin.find("if (!s_sdfat.exists(\"/birds\")"):writer_begin.find("s_writer =")]
require("if (detail) {" not in directory_setup,
        "static sticker must create its species directory instead of depending on a detail download")
require("!s_sdfat.exists(directory) && !s_sdfat.mkdir(directory)" in directory_setup,
        "a first-seen species directory must be created and checked before opening sticker.part")
require("!s_sdfat.exists(\"/birds\") && !s_sdfat.mkdir(\"/birds\")" in directory_setup,
        "the top-level birds directory must also be created and checked")
require("cacheSetProgressCallback" in header and "cacheSetProgressCallback" in source,
        "long cache validation must expose a radar progress callback")
require("cacheProgress();" in body(source, "bool crc32File") and
        "cacheProgress();" in body(source, "bool nextLine"),
        "CRC and manifest reads must keep the radar alive during long validations")
app = read("src/app_birdnet.cpp")
require("cacheSetProgressCallback(serviceRadar);" in body(app, "void appBirdnetSetup"),
        "app must connect cache validation to the existing throttled radar service")
require("s_detailLoading" in body(app, "void serviceRadar"),
        "radar callbacks must stop as soon as the linking page replaces the radar")
accept = body(app, "void acceptResult")
require("s_detailLoading = true" in accept and "s_detailLoading = false" in accept,
        "detail loading must suppress callbacks until the detail player returns")

with tempfile.TemporaryDirectory(prefix="crc32-test-") as temporary:
    executable = Path(temporary) / "crc32-test"
    sources = [str(ROOT / "tools" / "host_crc32_test.cpp")]
    if (ROOT / "src" / "crc32.cpp").exists():
        sources.insert(0, str(ROOT / "src" / "crc32.cpp"))
    compile_result = subprocess.run([
        "c++", "-std=c++17", "-I", str(ROOT / "include"), *sources, "-o", str(executable)
    ], capture_output=True, text=True)
    require(compile_result.returncode == 0, f"CRC32 host test failed to build: {compile_result.stderr[-800:]}")
    if compile_result.returncode == 0:
        run_result = subprocess.run([str(executable)], capture_output=True, text=True)
        require(run_result.returncode == 0 and "passed" in run_result.stdout,
                f"CRC32 host test failed: {run_result.stdout.strip()} {run_result.stderr.strip()}")

font = read("src/chinese_text.cpp")
require("sdLock" in font and "sdUnlock" in font,
        "font stream must share the SdFs mutex")
font_read = body(font, "unsigned long fontStreamRead")
require("sdLock" in font_read and "sdUnlock" in font_read,
        "font seek/read must be serialized with cache writes")

if failures:
    for failure in failures:
        print(f"FAIL: {failure}")
    sys.exit(1)
print("TF cache checks passed: safe paths, paired CRC, meta-last commit, stale/error states and SdFs locking")
