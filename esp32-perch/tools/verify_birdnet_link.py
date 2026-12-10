#!/usr/bin/env python3
from pathlib import Path
import sys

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


header = read("include/birdnet_link.h")
source = read("src/birdnet_link.cpp")
for name in ("linkSendPcm", "linkService", "linkPoll", "linkAbort", "linkTakeResult", "linkLog",
             "linkHostExternalAudio"):
    require(name in header, f"header lacks {name}")
require("void (*onProgress)()" in header, "PCM upload must accept a radar progress callback")
for token in ("LINK_MAX_PAYLOAD = 8192", "LINK_MAX_PATH = 128", "LINK_MAX_TEXT = 2048"):
    require(token in header, f"missing bound: {token}")
for name in ("waitAck", "sendAck", "sendNack", "readExact", "resetTransaction", "crc32Update"):
    require(name in source, f"link lacks {name}")
for token in ("REC_START", "REC_DATA", "REC_END", "FILE_BEGIN", "FILE_DATA", "FILE_END",
              "CACHE_QUERY", "RESULT", "ABORT", "expectedSequence", "receivedBytes"):
    require(token in source, f"link lacks protocol element {token}")
require("uint8_t payload[LINK_MAX_PAYLOAD]" not in source,
        "large frame payload must not occupy internal RAM inline")
require("heap_caps_malloc(LINK_MAX_PAYLOAD + 24, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)" in source,
        "the complete UDP datagram must use a one-time PSRAM allocation")
require("s_frame.payload = s_packet + 20" in source,
        "frame payload must point inside the complete datagram buffer")
require("heap_caps_free" not in source,
        "frame payload must remain allocated for the process lifetime instead of churning")
allocation_safe_source = source.replace("heap_caps_malloc", "")
require("malloc(" not in allocation_safe_source and "new " not in allocation_safe_source,
        "link must not allocate per frame; only the one-time PSRAM payload is allowed")
require("WiFi.mode(WIFI_STA)" in source and
        "WiFi.begin(PERCH_WIFI_SSID, PERCH_WIFI_PASSWORD)" in source,
        "firmware must join the existing router LAN instead of creating an access point")
require("WiFi.begin();" in source,
        "empty build-time credentials must fall back to the router config already stored on the device")
require("#include <ESPmDNS.h>" in source and "MDNS.begin(\"perch\")" in source,
        "firmware must advertise perch.local on the router LAN")
require("link: WiFi status=" in source and "link: ip=" in source and "link: mdns=" in source,
        "firmware must report WiFi, IP and mDNS states without exposing router credentials")
require("WiFi.softAP" not in source and "perch1234" not in source,
        "firmware must not create the PERCH access point or embed its password")
require("s_udp.begin(8765)" in source and "MDNS.addService(\"pbrd\", \"udp\", 8765)" in source,
        "firmware must listen for UDP datagrams and advertise UDP on port 8765")
require("linkAvailable" in source and "linkRead" in source and "linkWrite" in source,
        "all link I/O must use the UDP transport wrapper")
for signature, token in (("int linkAvailable", "Serial.available()"),
                         ("int linkRead", "Serial.read()"),
                         ("size_t linkWrite", "Serial.write(data, length)")):
    section = body(source, signature)
    require("LYREBIRD_RADAR_PREVIEW" in section and token in section,
            f"preview USB transport lacks {token} in {signature}")
require("cacheLookup" in source, "file transfer must query paired cache before sending")
init = body(source, "void linkInit")
require("s_hostExternalAudio = false" in init,
        "link initialization must restore the default board-audio mode")
require('memcmp(s_frame.payload, "host-audio-external", 19)' in source and
        "s_hostExternalAudio = true" in source,
        "host external-audio announcements must select the Mac/DJI bypass")
require('memcmp(s_frame.payload, "host-online", 11)' in source and
        "s_hostExternalAudio = false" in source,
        "ordinary host-online announcements must restore board-audio mode")
require("return s_hostExternalAudio" in body(source, "bool linkHostExternalAudio()"),
        "application must be able to query the announced host audio mode")
require("#if !LYREBIRD_RADAR_PREVIEW" in init,
        "USB-only preview must not allocate WiFi/mDNS tasks")
require(body(source, "void linkService").strip().startswith("#if !LYREBIRD_RADAR_PREVIEW"),
        "preview linkService must not poll WiFi")
require("cacheWriterAbort" in source, "abort must discard partial cache file")
main = read("src/main.cpp")
rx_config = main.find("Serial.setRxBufferSize(4096);")
serial_begin = main.find("Serial.begin(115200);")
require(rx_config >= 0 and serial_begin > rx_config,
        "HWCDC RX must stream 4096-byte frames without a larger allocation that starves mDNS")
require("resetTransaction" in body(source, "void linkAbort"), "ABORT must reset transaction state")
require("offset" in body(source, "void sendNack"), "NACK must include confirmed byte offset")

send = body(source, "bool linkSendPcm(")
wait_ack = body(source, "bool waitAck(")
require("onProgress();" in wait_ack, "ACK waits must service the radar instead of freezing it")
require("onProgress" in send, "PCM must forward the radar callback into every ACK wait")
require("waitAck" in send, "PCM must stop and wait for each ACK")
require("sequence" in send and "offset" in send, "PCM ACK must validate sequence and offset")
require("REC_END" in send and "crc" in send, "PCM needs independent REC_END with full CRC")
require("length - offset > 1200 ? 1200 : length - offset" in send,
        "device-to-host PCM datagrams must use the same 1200-byte MTU-safe chunk size")

poll = body(source, "void linkPoll(void (*onProgress)())")
require(poll, "linkPoll must accept an optional radar progress callback")
require("active ? 4 : 1" in poll, "file/live activity must allow exactly four frames per poll")
require("while (available)" not in poll and "while (linkAvailable" not in poll,
        "link polling must never drain without a hard bound")
require("frameNumber" in poll or "frameIndex" in poll,
        "the fifth frame must remain for the next poll")
for token in ("FILE_DATA", "LIVE_AUDIO_DATA", "onProgress();"):
    require(token in poll, f"bounded poll lacks {token}")
read_frame = body(source, "bool readFrame")
require("if (length && !s_frame.payload) return false;" in read_frame,
        "a failed PSRAM allocation must reject payload reads without dereferencing null")
require("readExact(frame.payload, length, 5000)" in read_frame,
        "WiFi payloads need a 5000 ms fragmented-read budget instead of the 2 ms idle poll budget")
require("readExact(expectedCrcBytes, sizeof(expectedCrcBytes), 5000)" in read_frame,
        "WiFi CRC bytes need the same fragmented-read budget as the payload")
read_exact = body(source, "bool readExact")
require("linkReadBytes" in read_exact and "length - received" in read_exact,
        "fragmented frames must drain the currently available bytes in bulk")
require("linkRead();" not in read_exact,
        "payload reception must not block the radar with one WiFi call per byte")
read_bytes = body(source, "int linkReadBytes")
require("s_packet + s_packetRead" in read_bytes and "s_packetRead += count" in read_bytes,
        "UDP reads must consume only the current datagram")
require("s_packetLength != length + 24" in read_frame and
        "sendBytes(s_packet, 20 + length + 4)" in source,
        "each UDP datagram must contain exactly one complete PBRD frame")
file_data = body(source, "void handleFileData")
file_end = body(source, "void handleFileEnd")
require("frame.sequence != " in file_data, "receiver must reject out-of-order chunks")
require("expectedSequence" in file_data and "receivedBytes" in file_data,
        "receiver must report current expected sequence/offset")
require("sendAck(frame.type, frame.transaction, frame.sequence, receivedBytes, 0);" in file_data,
        "FILE_DATA ACK must confirm the received sequence, not the next expected sequence")
require("ACK_REQUIRED = 1" in source and "frame.flags & ACK_REQUIRED" in file_data,
        "receiver must acknowledge only batch boundaries, duplicates and errors")
require("if (frame.flags & ACK_REQUIRED)" in file_data,
        "ordinary in-batch frames must not trigger individual ACK round trips")
require("FILE_END" in poll and "cacheWriterFinish" in file_end,
        "receiver must finish files only after CRC validation")
for token in ("DETAIL_QUERY", "DETAIL_PROGRESS", "detailStatus", "recipeVersion",
              "LinkDetailProgress", "linkTakeDetailProgress"):
    require(token in header and token in source, f"detail link lacks {token}")
file_begin = body(source, "void handleFileBegin")
for token in ("frame.payloadLength != 57", "frame.payloadLength != 73", "recipeVersion",
              "cacheWriterBegin(kind, name, recipe"):
    require(token in file_begin, f"detail FILE_BEGIN lacks {token}")
detail_query = body(source, "void handleDetailQuery")
require("frame.payloadLength != 129" in detail_query,
        "DETAIL_QUERY must be scientific[48] + map[65] + recipe[16]")
require("cacheLookupDetail" in detail_query, "DETAIL_QUERY must validate the full package")
result = body(source, "void parseResult")
require("detailStatus" in result and "recipeVersion" in result and "recordingVersion" in result,
        "RESULT must carry detail availability, static recipe and recording version")
call_query = body(source, "void handleCallQuery")
require("frame.payloadLength != 129" in call_query and "cacheLookupCall" in call_query,
        "CALL_QUERY must be 129 bytes and validate the current recording")
world_query = body(source, "void handleWorldQuery")
require("frame.payloadLength != 4" in world_query and "cacheLookupWorld" in world_query,
        "WORLD_QUERY must carry one uint32 CRC and validate the shared background")

require("WiFi.setSleep(false);" in source,
        "latency-sensitive UDP must not enter modem sleep between small ACK batches")
for token in ("WiFiUDP", "parsePacket", "beginPacket", "endPacket", "remoteIP", "remotePort"):
    require(token in source, f"UDP link lacks {token}")
udp_write = body(source, "size_t linkWrite")
for token in ("UDP begin failed", "UDP finish failed", "errno", "s_peerPort"):
    require(token in udp_write, f"UDP send diagnostics lack {token}")
for forbidden in ("WiFiServer", "WiFiClient", "s_server", "s_client"):
    require(forbidden not in source, f"TCP-only path must not remain in the UDP firmware: {forbidden}")
result = body(source, "void parseResult")
require("sendAck(RESULT" in result, "a valid RESULT must be acknowledged for UDP retransmission")
require("s_lastResultTransaction == frame.transaction" in result,
        "a duplicate RESULT must be acknowledged without reopening the detail")
require("s_fileCompleted && s_completedFileTransaction == frame.transaction" in file_end and
        "s_completedFileSize" in file_end,
        "a completed FILE_END must be idempotent when its ACK is lost")
require("frame.sequence < expectedSequence" in file_data and
        "frame.sequence != expectedSequence" in file_data,
        "duplicate and out-of-order DATA must take different paths")
live_data = body(source, "void handleLiveAudioData")
require("frame.transaction != s_liveAudioTransaction" in live_data and
        "frame.sequence < liveAudioExpectedSequence()" in live_data,
        "LIVE DATA must reject stale transactions and deduplicate retries")

capture = body(source, "bool linkManualCapture")
require("bool linkManualCapture" in header,
        "manual capture needs a reliable protocol function rather than a fire-and-forget log")
require(capture, "manual capture must implement the reliable protocol function")
require("sendFrame(LOG, transaction, 0" in capture and "ACK_REQUIRED" in capture,
        "manual capture control frames must request acknowledgement")
require("waitAck(LOG, transaction, 0, 0, 200, onProgress)" in capture,
        "manual capture must wait for the matching ACK with a bounded timeout")
require("attempt < 2" in capture and "++attempt" in capture,
        "a lost manual capture command or ACK must retry three times")
require("onProgress" in capture, "manual capture retries must keep the radar responsive")
app = read("src/app_birdnet.cpp")
for message in ("app: manual record begin", "app: manual record end", "app: manual record cancel"):
    require(f'linkManualCapture("{message}", serviceRadar)' in app,
            f"{message} must use reliable delivery")

if failures:
    for failure in failures:
        print(f"FAIL: {failure}")
    sys.exit(1)
print("BirdNET USB link checks passed: bounded frames, stop-wait ACK, offsets, abort and cache queries")
