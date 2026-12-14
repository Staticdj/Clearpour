"""
Minimal STOMP 1.2 client over a TLS socket - enough to subscribe to the MAX API
Gateway and read live MESSAGE frames. No external dependency (the integrator doc
notes STOMP client libraries are a mixed bag and suggests driving the protocol
directly over a TLS connection).

Scope on purpose: CONNECT, SUBSCRIBE, read MESSAGE/ERROR/RECEIPT frames, send
ACK, DISCONNECT. AVDA is a read-only stream, so there is no SEND of app data.

Frames are text headers + NUL-terminated body. MESSAGE bodies from the MAX API
are binary Avro, so the body is kept as raw bytes, not decoded as text.
"""
import socket
import ssl
import time

NUL = b"\x00"


class StompError(Exception):
    pass


class Frame:
    __slots__ = ("command", "headers", "body")

    def __init__(self, command, headers, body):
        self.command = command
        self.headers = headers
        self.body = body


def _encode(command, headers, body=b""):
    lines = [command.encode("ascii")]
    for k, v in headers.items():
        # escape per STOMP 1.2 for header values
        v = (str(v).replace("\\", "\\\\").replace("\n", "\\n")
             .replace("\r", "\\r").replace(":", "\\c"))
        lines.append(f"{k}:{v}".encode("utf-8"))
    return b"\n".join(lines) + b"\n\n" + body + NUL


class StompTLSClient:
    def __init__(self, host, port, client_cert, client_key, server_ca,
                 connect_timeout=20, read_timeout=90):
        self.host = host
        self.port = int(port)
        self.client_cert = client_cert
        self.client_key = client_key
        self.server_ca = server_ca
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout
        self.sock = None
        self._buf = b""

    # -- connection --------------------------------------------------------
    def connect(self, login=None, passcode=None, heartbeat=(10000, 10000)):
        ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH,
                                         cafile=self.server_ca)
        ctx.load_cert_chain(certfile=self.client_cert, keyfile=self.client_key)
        raw = socket.create_connection((self.host, self.port),
                                       timeout=self.connect_timeout)
        self.sock = ctx.wrap_socket(raw, server_hostname=self.host)
        self.sock.settimeout(self.read_timeout)
        headers = {"accept-version": "1.2", "host": self.host,
                   "heart-beat": f"{heartbeat[0]},{heartbeat[1]}"}
        if login is not None:
            headers["login"] = login
        if passcode is not None:
            headers["passcode"] = passcode
        self._send(_encode("CONNECT", headers))
        f = self.read_frame()
        if f is None or f.command not in ("CONNECTED",):
            raise StompError(f"CONNECT failed: {f.command if f else 'no reply'} "
                             f"{f.body[:200] if f else ''}")
        return f

    def subscribe(self, destination, sub_id="1", ack="auto", extra=None):
        headers = {"id": sub_id, "destination": destination, "ack": ack}
        if extra:
            headers.update(extra)
        self._send(_encode("SUBSCRIBE", headers))

    def ack(self, message_id, sub_id="1"):
        self._send(_encode("ACK", {"id": message_id, "subscription": sub_id}))

    def disconnect(self):
        try:
            if self.sock:
                self._send(_encode("DISCONNECT", {"receipt": "bye"}))
        except Exception:
            pass
        self.close()

    def close(self):
        try:
            if self.sock:
                self.sock.close()
        finally:
            self.sock = None
            self._buf = b""

    # -- io ----------------------------------------------------------------
    def _send(self, data):
        self.sock.sendall(data)

    def _fill(self):
        chunk = self.sock.recv(65536)
        if not chunk:
            raise StompError("connection closed by server")
        self._buf += chunk

    def read_frame(self):
        """Return the next Frame, or None on a heart-beat/newline keepalive."""
        # find the terminating NUL of the next frame
        while NUL not in self._buf:
            self._fill()
        raw, self._buf = self._buf.split(NUL, 1)
        # server heart-beats are lone EOLs between frames
        raw = raw.lstrip(b"\n").lstrip(b"\r\n")
        if not raw:
            return None
        head, _, body = raw.partition(b"\n\n")
        lines = head.split(b"\n")
        command = lines[0].decode("ascii").strip()
        headers = {}
        for line in lines[1:]:
            if b":" not in line:
                continue
            k, _, v = line.partition(b":")
            key = k.decode("utf-8")
            val = (v.decode("utf-8").replace("\\c", ":").replace("\\n", "\n")
                   .replace("\\r", "\r").replace("\\\\", "\\"))
            headers.setdefault(key, val)
        return Frame(command, headers, body)

    def messages(self):
        """Yield MESSAGE frames forever. Raises StompError on ERROR/closure."""
        while True:
            try:
                f = self.read_frame()
            except socket.timeout:
                continue
            if f is None:
                continue
            if f.command == "MESSAGE":
                yield f
            elif f.command == "ERROR":
                raise StompError(f"server ERROR: {f.headers.get('message')} "
                                 f"{f.body[:300]!r}")
            elif f.command == "RECEIPT":
                continue
