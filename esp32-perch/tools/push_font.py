#!/usr/bin/env python3
import argparse
import time
import zlib
from pathlib import Path

import serial

ROOT = Path(__file__).resolve().parent.parent
CHUNK_SIZE = 2048


def read_line(port, timeout):
    deadline = time.monotonic() + timeout
    data = bytearray()
    while time.monotonic() < deadline:
        data.extend(port.read(max(1, port.in_waiting)))
        if b"\n" not in data:
            continue
        line, _, remainder = data.partition(b"\n")
        data = bytearray(remainder)
        text = line.decode("utf-8", errors="replace").strip()
        if text.startswith("FONT_DEBUG"):
            print(text, flush=True)
        if text.startswith("FONT_"):
            return text
        print(text, flush=True)
    raise TimeoutError("timed out waiting for the device")


def wait_for(port, prefixes, timeout=30):
    while True:
        line = read_line(port, timeout)
        if line.startswith("FONT_ERROR"):
            raise RuntimeError(line)
        if any(line.startswith(prefix) for prefix in prefixes):
            return line


def send_begin(port, name, size, crc):
    port.write(f"FONT_BEGIN {name} {size} {crc:08X}\n".encode())
    response = wait_for(port, ("FONT_READY",), 30)
    if response != f"FONT_READY {name}":
        raise RuntimeError(f"unexpected response: {response}")


def send_chunk(port, offset, chunk, file_crc):
    chunk_crc = zlib.crc32(chunk)
    expected_file_crc = zlib.crc32(chunk, file_crc)
    for _ in range(5):
        port.write(chunk)
        port.write(f"{chunk_crc:08X}\n".encode())
        response = wait_for(port, ("FONT_ACK", "FONT_RETRY"), 15)
        if response.startswith("FONT_ACK"):
            fields = response.split()
            if int(fields[1]) != offset + len(chunk) or int(fields[2], 16) != expected_file_crc:
                raise RuntimeError(f"bad acknowledgement: {response}")
            return expected_file_crc
        if int(response.split()[1]) != offset:
            raise RuntimeError(f"bad retry offset: {response}")
    raise RuntimeError(f"chunk {offset} failed after five attempts")


def transfer(port_name, source):
    data = source.read_bytes()
    name = source.name
    full_crc = zlib.crc32(data)
    with serial.Serial(port_name, 115200, timeout=1, exclusive=True) as port:
        port.dtr = False
        port.rts = True
        time.sleep(0.15)
        port.rts = False
        port.reset_input_buffer()
        wait_for(port, ("FONT_RECEIVER_READY",), 30)
        port.dtr = True
        send_begin(port, name, len(data), full_crc)
        file_crc = 0
        for offset in range(0, len(data), CHUNK_SIZE):
            file_crc = send_chunk(port, offset, data[offset:offset + CHUNK_SIZE], file_crc)
            if offset % (CHUNK_SIZE * 128) == 0:
                print(f"{name}: {offset + CHUNK_SIZE}/{len(data)} bytes", flush=True)
        port.write(b"FONT_END\n")
        response = wait_for(port, ("FONT_DONE",), 20)
        if response != f"FONT_DONE {name} {full_crc:08X}":
            raise RuntimeError(f"verification failed: {response}")
        print(f"{name}: verified {len(data)} bytes, CRC32 {full_crc:08X}", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Copy Chinese font files to the board's TF card")
    parser.add_argument("--port", default="/dev/cu.usbmodem3101")
    parser.add_argument("files", nargs="*", type=Path,
                        default=[ROOT / "assets/fonts/NotoSansSC.ttf", ROOT / "assets/fonts/OFL.txt"])
    args = parser.parse_args()
    for source in args.files:
        if not source.is_file():
            raise FileNotFoundError(source)
        transfer(args.port, source)
    print("All font files transferred and verified.")


if __name__ == "__main__":
    main()
