"""Small retrying TCP adapter with the serial methods used by the bridge."""
import select
import socket
import time


class WifiSerial:
    def __init__(self, host, port, connector=None, idle_timeout=10, clock=time.monotonic):
        self.host = host
        self.port = port
        self.connector = connector or socket.create_connection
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
        try:
            self._socket = self.connector((self.host, self.port), 1)
            self._socket.settimeout(0.02)
            self._socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.generation += 1
            self._last_activity = self.clock()
            return True
        except OSError:
            self._socket = None
            return False

    def _disconnect(self):
        if self._socket is not None:
            self._socket.close()
            self._socket = None

    @property
    def in_waiting(self):
        if not self._connect():
            return 0
        readable, _, _ = select.select([self._socket], [], [], 0)
        return 1 if readable else 0

    def read(self, length):
        if not self._connect():
            return b""
        try:
            self._socket.settimeout(0.02)
            data = self._socket.recv(max(1, length))
            if not data:
                self._disconnect()
            else:
                self._last_activity = self.clock()
            return data
        except socket.timeout:
            if self.clock() - self._last_activity >= self.idle_timeout:
                self._disconnect()
            return b""
        except OSError:
            self._disconnect()
            return b""

    def write(self, data):
        if not self._connect():
            raise RuntimeError("WiFi bridge not connected")
        try:
            self._socket.settimeout(1.0)
            self._socket.sendall(data)
            self._last_activity = self.clock()
            return len(data)
        except OSError:
            self._disconnect()
            raise RuntimeError("WiFi bridge not connected")

    def reset_input_buffer(self):
        pass
