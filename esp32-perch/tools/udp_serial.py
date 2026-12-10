"""Retrying UDP adapter with the serial methods used by the bridge."""
import select
import socket
import time


class UdpSerial:
    def __init__(self, host, port, connector=None, idle_timeout=0, clock=time.monotonic):
        self.host = host
        self.port = port
        self.connector = connector or socket.socket
        self.idle_timeout = idle_timeout
        self.clock = clock
        self.generation = 0
        self._last_activity = self.clock()
        self._socket = None
        self.dtr = False
        self.rts = False

    def _connect(self):
        if self._socket is not None:
            return True
        sock = None
        try:
            sock = self.connector(socket.AF_INET, socket.SOCK_DGRAM)
            sock.connect((self.host, self.port))
            sock.settimeout(0.02)
            self._socket = sock
            self.generation += 1
            self._last_activity = self.clock()
            return True
        except OSError:
            if sock is not None:
                sock.close()
            return False

    def _disconnect(self):
        if self._socket is not None:
            self._socket.close()
            self._socket = None

    @property
    def in_waiting(self):
        if not self._connect():
            return 0
        try:
            readable, _, _ = select.select([self._socket], [], [], 0)
            return 1 if readable else 0
        except OSError:
            self._disconnect()
            return 0

    def read(self, length):
        if not self._connect():
            return b""
        try:
            self._socket.settimeout(0.02)
            data = self._socket.recv(max(1, length))
            self._last_activity = self.clock()
            return data
        except socket.timeout:
            if self.idle_timeout > 0 and self.clock() - self._last_activity >= self.idle_timeout:
                self._disconnect()
            return b""
        except OSError:
            self._disconnect()
            return b""

    def write(self, data):
        for attempt in range(2):
            if not self._connect():
                raise RuntimeError("UDP bridge not connected")
            try:
                self._socket.settimeout(1.0)
                sent = self._socket.send(data)
                if sent != len(data):
                    raise OSError("short UDP datagram")
                self._last_activity = self.clock()
                return sent
            except OSError:
                self._disconnect()
                if attempt == 1:
                    raise RuntimeError("UDP bridge not connected")
        raise RuntimeError("UDP bridge not connected")

    def reset_input_buffer(self):
        pass
