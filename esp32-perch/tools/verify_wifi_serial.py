#!/usr/bin/env python3
import socket
import unittest
from unittest import mock

from wifi_serial import WifiSerial


class FakeSocket:
    def __init__(self, payload=b"PBRD", raise_timeout=False):
        self.payload = payload
        self.raise_timeout = raise_timeout
        self.sent = bytearray()
        self.closed = False
        self.timeout = None
        self.options = []

    def setsockopt(self, level, option, value):
        self.options.append((level, option, value))

    def settimeout(self, value):
        self.timeout = value

    def recv(self, length):
        if self.raise_timeout:
            raise socket.timeout()
        data, self.payload = self.payload[:length], self.payload[length:]
        return data

    def sendall(self, data):
        self.sent.extend(data)

    def close(self):
        self.closed = True


class WifiSerialTests(unittest.TestCase):
    def test_connect_read_write_and_in_waiting(self):
        sock = FakeSocket()
        adapter = WifiSerial("192.168.4.1", 8765, connector=lambda *_args: sock)
        with mock.patch("wifi_serial.select.select", return_value=([sock], [], [])):
            self.assertEqual(adapter.in_waiting, 1)
        self.assertEqual(adapter.read(2), b"PB")
        self.assertEqual(adapter.write(b"R"), 1)
        self.assertEqual(sock.sent, b"R")
        self.assertEqual(sock.timeout, 1.0)
        self.assertIn((socket.IPPROTO_TCP, socket.TCP_NODELAY, 1), sock.options)

    def test_failed_initial_connection_retries_on_next_read(self):
        sock = FakeSocket()
        calls = iter([OSError("not ready"), sock])
        def connect(*_args):
            result = next(calls)
            if isinstance(result, Exception):
                raise result
            return result

        adapter = WifiSerial("192.168.4.1", 8765, connector=connect)
        self.assertEqual(adapter.read(1), b"")
        with mock.patch("wifi_serial.select.select", return_value=([sock], [], [])):
            self.assertEqual(adapter.in_waiting, 1)
        self.assertEqual(adapter.read(1), b"P")

    def test_write_requires_connection(self):
        adapter = WifiSerial("192.168.4.1", 8765,
                             connector=mock.Mock(side_effect=OSError("offline")))
        with self.assertRaisesRegex(RuntimeError, "not connected"):
            adapter.write(b"data")

    def test_disconnect_reconnects(self):
        first = FakeSocket(b"")
        second = FakeSocket(b"P")
        sockets = iter([first, second])
        adapter = WifiSerial("192.168.4.1", 8765, connector=lambda *_args: next(sockets))
        self.assertEqual(adapter.read(1), b"")
        self.assertTrue(first.closed)
        self.assertEqual(adapter.read(1), b"P")
        self.assertIn((socket.IPPROTO_TCP, socket.TCP_NODELAY, 1), first.options)
        self.assertIn((socket.IPPROTO_TCP, socket.TCP_NODELAY, 1), second.options)

    def test_idle_connection_reconnects_and_advances_generation(self):
        first = FakeSocket(raise_timeout=True)
        second = FakeSocket(b"P")
        sockets = iter([first, second])
        now = [0.0]
        adapter = WifiSerial("192.168.4.1", 8765, connector=lambda *_args: next(sockets),
                             idle_timeout=5, clock=lambda: now[0])
        self.assertEqual(adapter.read(1), b"")
        now[0] = 6.0
        self.assertEqual(adapter.read(1), b"")
        self.assertTrue(first.closed)
        self.assertEqual(adapter.read(1), b"P")
        self.assertEqual(adapter.generation, 2)

    def test_new_generation_resets_bridge_frame_reader(self):
        from types import SimpleNamespace
        from birdnet_bridge import SerialBirdnetHost
        from birdnet_protocol import FrameReader

        host = SerialBirdnetHost.__new__(SerialBirdnetHost)
        host.serial = SimpleNamespace(generation=1, in_waiting=1)
        host.serial.read = lambda _length: b""
        host.reader = FrameReader()
        host.queue = []
        host._wifi_generation = None
        host.next_frame(timeout=0.01)
        host.reader.feed(b"P")
        host.serial.generation = 2
        host.next_frame(timeout=0.01)
        self.assertEqual(host.reader._buffer, b"")


if __name__ == "__main__":
    unittest.main()
