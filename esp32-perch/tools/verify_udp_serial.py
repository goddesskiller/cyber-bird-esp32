#!/usr/bin/env python3
import socket
import unittest
from unittest import mock

from udp_serial import UdpSerial


class FakeDatagramSocket:
    def __init__(self, payload=b"PBRD", raise_timeout=False):
        self.payload = payload
        self.raise_timeout = raise_timeout
        self.sent = []
        self.closed = False
        self.timeout = None
        self.options = []
        self.address = None

    def connect(self, address):
        self.address = address

    def setsockopt(self, level, option, value):
        self.options.append((level, option, value))

    def settimeout(self, value):
        self.timeout = value

    def recv(self, length):
        if self.raise_timeout:
            self.raise_timeout -= 1
            raise socket.timeout()
        data, self.payload = self.payload[:length], self.payload[length:]
        return data

    def send(self, data):
        self.sent.append(bytes(data))
        return len(data)

    def close(self):
        self.closed = True


class UdpSerialTests(unittest.TestCase):
    def test_datagram_read_write_and_timeout_split(self):
        sock = FakeDatagramSocket()
        adapter = UdpSerial("192.168.2.34", 8765, connector=lambda *_args: sock)
        with mock.patch("udp_serial.select.select", return_value=([sock], [], [])):
            self.assertEqual(adapter.in_waiting, 1)
        self.assertEqual(adapter.read(2), b"PB")
        self.assertEqual(adapter.write(b"R"), 1)
        self.assertEqual(sock.sent, [b"R"])
        self.assertEqual(sock.timeout, 1.0)
        self.assertEqual(sock.address, ("192.168.2.34", 8765))
        self.assertNotIn((socket.IPPROTO_TCP, socket.TCP_NODELAY, 1), sock.options)

    def test_large_frame_is_one_datagram(self):
        sock = FakeDatagramSocket()
        adapter = UdpSerial("192.168.2.34", 8765, connector=lambda *_args: sock)
        payload = bytes(range(256)) * 5
        self.assertEqual(adapter.write(payload), len(payload))
        self.assertEqual(sock.sent, [payload])
        self.assertEqual(len(sock.sent), 1)

    def test_failed_connection_retries(self):
        sock = FakeDatagramSocket()
        calls = iter([OSError("not ready"), sock])

        def connect(*_args):
            result = next(calls)
            if isinstance(result, Exception):
                raise result
            return result

        adapter = UdpSerial("192.168.2.34", 8765, connector=connect)
        self.assertEqual(adapter.read(1), b"")
        with mock.patch("udp_serial.select.select", return_value=([sock], [], [])):
            self.assertEqual(adapter.in_waiting, 1)
        self.assertEqual(adapter.read(1), b"P")

    def test_transient_send_error_reconnects_once(self):
        first = FakeDatagramSocket()
        first.send = mock.Mock(side_effect=OSError(49, "Can't assign requested address"))
        second = FakeDatagramSocket()
        sockets = iter([first, second])
        adapter = UdpSerial("192.168.2.34", 8765, connector=lambda *_args: next(sockets))
        self.assertEqual(adapter.write(b"abc"), 3)
        self.assertTrue(first.closed)
        self.assertEqual(second.sent, [b"abc"])
        self.assertEqual(adapter.generation, 2)

    def test_idle_keepalive_preserves_socket_and_generation(self):
        sock = FakeDatagramSocket(b"P", raise_timeout=1)
        now = [0.0]
        adapter = UdpSerial("192.168.2.34", 8765, connector=lambda *_args: sock,
                            idle_timeout=0, clock=lambda: now[0])
        self.assertEqual(adapter.read(1), b"")
        now[0] = 3600.0
        self.assertEqual(adapter.read(1), b"P")
        self.assertFalse(sock.closed)
        self.assertEqual(adapter.generation, 1)


if __name__ == "__main__":
    unittest.main()
