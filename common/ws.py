"""Minimal pure-stdlib RFC 6455 WebSocket framing over TCP/TLS sockets.

Designed specifically for FPGA Nexus gateway-to-server JSON control channels:
- Outbound authenticated ``wss://`` client handshake (Bearer token header)
- Server-side HTTP/1.1 Upgrade validation and ``Sec-WebSocket-Accept`` computation
- Text, Ping, Pong, and Close frames with strict masking and payload-size caps
- Thread-safe writes via internal send lock
- Zero external dependencies
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import threading
from typing import Dict, Optional, Tuple
from urllib.parse import urlparse

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
DEFAULT_MAX_FRAME_BYTES = 1 * 1024 * 1024  # 1 MiB cap for control JSON frames

OP_CONT = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA


class WebSocketError(OSError):
    """Raised on handshake, framing, size limit, or protocol violations."""


def compute_accept_key(client_key: str) -> str:
    raw = (client_key.strip() + WS_GUID).encode("ascii")
    return base64.b64encode(hashlib.sha1(raw).digest()).decode("ascii")


def format_host_header(host: str, port: int) -> str:
    """Format HTTP Host header per RFC 9110 (brackets bare IPv6 literals)."""
    h = (host or "").strip()
    if ":" in h and not h.startswith("["):
        return f"[{h}]:{port}"
    return f"{h}:{port}"


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise WebSocketError("WebSocket connection closed unexpectedly")
        buf.extend(chunk)
    return bytes(buf)


def _xor_mask(data: bytes, mask: bytes) -> bytes:
    return bytes(b ^ mask[i & 3] for i, b in enumerate(data))


class WebSocketConnection:
    """Bidirectional RFC 6455 connection wrapper for text/JSON control messages."""

    def __init__(
        self,
        sock: socket.socket,
        *,
        is_client: bool,
        max_frame_bytes: int = DEFAULT_MAX_FRAME_BYTES,
    ) -> None:
        self.sock = sock
        self.is_client = is_client
        self.max_frame_bytes = max_frame_bytes
        self._send_lock = threading.Lock()
        self._closed = False

    def send_frame(self, opcode: int, payload: bytes) -> None:
        if self._closed:
            raise WebSocketError("WebSocket is closed")
        length = len(payload)
        if length > self.max_frame_bytes:
            raise WebSocketError(f"Frame payload {length} exceeds cap {self.max_frame_bytes}")
        header = bytearray()
        header.append(0x80 | (opcode & 0x0F))  # FIN=1
        mask_bit = 0x80 if self.is_client else 0x00
        if length < 126:
            header.append(mask_bit | length)
        elif length < 65536:
            header.append(mask_bit | 126)
            header.extend(struct.pack(">H", length))
        else:
            header.append(mask_bit | 127)
            header.extend(struct.pack(">Q", length))

        if self.is_client:
            mask = os.urandom(4)
            header.extend(mask)
            frame = bytes(header) + _xor_mask(payload, mask)
        else:
            frame = bytes(header) + payload

        with self._send_lock:
            self.sock.sendall(frame)

    def send_json(self, obj: Dict[str, object]) -> None:
        data = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        self.send_frame(OP_TEXT, data)

    def send_ping(self, payload: bytes = b"ping") -> None:
        self.send_frame(OP_PING, payload[:125])

    def _read_single_frame(self) -> Tuple[bool, int, bytes]:
        b1, b2 = _recv_exact(self.sock, 2)
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if self.is_client and masked:
            raise WebSocketError("Server sent masked frame (RFC 6455 violation)")
        if (not self.is_client) and (not masked):
            raise WebSocketError("Client sent unmasked frame (RFC 6455 violation)")
        if length == 126:
            length = struct.unpack(">H", _recv_exact(self.sock, 2))[0]
        elif length == 127:
            length = struct.unpack(">Q", _recv_exact(self.sock, 8))[0]
        if length > self.max_frame_bytes:
            raise WebSocketError(f"Incoming frame {length} exceeds cap {self.max_frame_bytes}")
        mask = _recv_exact(self.sock, 4) if masked else None
        payload = _recv_exact(self.sock, length) if length else b""
        if mask is not None:
            payload = _xor_mask(payload, mask)
        return fin, opcode, payload

    def recv_json(self, timeout: Optional[float] = None) -> Optional[Dict[str, object]]:
        """Receive next JSON text message; handles Ping/Pong/Close transparently.

        Returns ``None`` on graceful CLOSE frame. Raises ``socket.timeout`` on timeout.
        """
        old_timeout = self.sock.gettimeout()
        if timeout is not None:
            self.sock.settimeout(timeout)
        try:
            chunks = bytearray()
            expecting_cont = False
            while True:
                fin, opcode, payload = self._read_single_frame()
                if opcode == OP_CLOSE:
                    self.close()
                    return None
                if opcode == OP_PING:
                    try:
                        self.send_frame(OP_PONG, payload[:125])
                    except OSError:
                        pass
                    continue
                if opcode == OP_PONG:
                    continue
                if opcode == OP_TEXT:
                    if expecting_cont:
                        raise WebSocketError("Unexpected TEXT frame during fragmented message")
                    chunks.extend(payload)
                    if fin:
                        try:
                            obj = json.loads(chunks.decode("utf-8"))
                        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                            raise WebSocketError(f"Invalid JSON payload: {exc}") from exc
                        if not isinstance(obj, dict):
                            raise WebSocketError("Control message JSON must be an object")
                        return obj
                    expecting_cont = True
                elif opcode == OP_CONT:
                    if not expecting_cont:
                        raise WebSocketError("Unexpected continuation frame")
                    if len(chunks) + len(payload) > self.max_frame_bytes:
                        raise WebSocketError("Fragmented message exceeds cap")
                    chunks.extend(payload)
                    if fin:
                        obj = json.loads(chunks.decode("utf-8"))
                        if not isinstance(obj, dict):
                            raise WebSocketError("Control message JSON must be an object")
                        return obj
                else:
                    raise WebSocketError(f"Unsupported WebSocket opcode: {opcode}")
        finally:
            if timeout is not None:
                try:
                    self.sock.settimeout(old_timeout)
                except OSError:
                    pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            with self._send_lock:
                mask = os.urandom(4) if self.is_client else b""
                hdr = bytes([0x80 | OP_CLOSE, (0x80 if self.is_client else 0x00) | 2]) + mask
                body = _xor_mask(struct.pack(">H", 1000), mask) if self.is_client else struct.pack(">H", 1000)
                self.sock.sendall(hdr + body)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def connect_ws(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    ssl_context: Optional[ssl.SSLContext] = None,
    timeout: float = 10.0,
) -> WebSocketConnection:
    """Open an outbound ``ws://`` or ``wss://`` RFC 6455 connection."""
    parsed = urlparse(url)
    if parsed.scheme not in ("ws", "wss"):
        raise WebSocketError(f"Unsupported WebSocket scheme: {parsed.scheme}")
    host = parsed.hostname
    if not host:
        raise WebSocketError("WebSocket URL missing host")
    port = parsed.port or (443 if parsed.scheme == "wss" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    raw_sock = socket.create_connection((host, port), timeout=timeout)
    if parsed.scheme == "wss":
        ctx = ssl_context or ssl.create_default_context()
        sock: socket.socket = ctx.wrap_socket(raw_sock, server_hostname=host)
    else:
        sock = raw_sock

    client_key = base64.b64encode(os.urandom(16)).decode("ascii")
    expected_accept = compute_accept_key(client_key)
    req_lines = [
        f"GET {path} HTTP/1.1",
        f"Host: {format_host_header(host, port)}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {client_key}",
        "Sec-WebSocket-Version: 13",
    ]
    if headers:
        for k, v in headers.items():
            if "\r" in k or "\n" in k or "\r" in v or "\n" in v:
                sock.close()
                raise WebSocketError("Header injection attempt rejected")
            req_lines.append(f"{k}: {v}")
    raw_req = ("\r\n".join(req_lines) + "\r\n\r\n").encode("ascii")
    sock.sendall(raw_req)

    # Read HTTP 101 response headers
    buf = bytearray()
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            sock.close()
            raise WebSocketError("Server closed socket during WebSocket handshake")
        buf.extend(chunk)
        if len(buf) > 16384:
            sock.close()
            raise WebSocketError("WebSocket handshake response too large")

    head_bytes = bytes(buf[: buf.index(b"\r\n\r\n")])
    lines = head_bytes.decode("latin1").split("\r\n")
    if not lines or "101" not in lines[0]:
        sock.close()
        raise WebSocketError(f"WebSocket upgrade rejected: {lines[0] if lines else 'empty'}")

    resp_headers: Dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            resp_headers[k.strip().lower()] = v.strip()

    if resp_headers.get("sec-websocket-accept") != expected_accept:
        sock.close()
        raise WebSocketError("Invalid Sec-WebSocket-Accept header")

    return WebSocketConnection(sock, is_client=True)
