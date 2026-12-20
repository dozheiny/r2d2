import json
import select
import socket
import socketserver
import subprocess
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> Any:
    """Load a JSON fixture captured from the live services (see tests/fixtures)."""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def sample_video(tmp_path) -> Path:
    """A 2 s 640x360 H.264/AAC clip, written without +faststart."""
    out = tmp_path / "sample.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=440",
            "-t", "2", "-c:v", "libx264", "-c:a", "aac", "-pix_fmt", "yuv420p",
            str(out),
        ],
        check=True,
    )
    return out


# --- a tiny real SOCKS5 proxy (no auth) that sends every connection to a local "ok" web server ---


def _recv_exact(conn: socket.socket, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = conn.recv(n - len(data))
        if not chunk:
            raise ConnectionError("client went away")
        data += chunk
    return data


class _Socks5Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        conn = self.request
        _version, n_methods = _recv_exact(conn, 2)
        _recv_exact(conn, n_methods)
        conn.sendall(b"\x05\x00")  # no authentication
        _version, _cmd, _reserved, address_type = _recv_exact(conn, 4)
        if address_type == 1:
            host = socket.inet_ntoa(_recv_exact(conn, 4))
        elif address_type == 3:
            host = _recv_exact(conn, _recv_exact(conn, 1)[0]).decode()
        else:
            host = socket.inet_ntop(socket.AF_INET6, _recv_exact(conn, 16))
        port = int.from_bytes(_recv_exact(conn, 2), "big")
        self.server.seen.append((host, port))
        with socket.create_connection(self.server.upstream) as upstream:
            conn.sendall(b"\x05\x00\x00\x01" + bytes(6))
            pair = {conn: upstream, upstream: conn}
            while True:
                readable, _, _ = select.select(list(pair), [], [], 5)
                if not readable:
                    return
                for sock in readable:
                    data = sock.recv(65536)
                    if not data:
                        return
                    pair[sock].sendall(data)


class _OkHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args) -> None:
        pass


@dataclass
class SocksProxy:
    port: int
    seen: list[tuple[str, int]] = field(default_factory=list)

    def url(self, scheme: str = "socks5h") -> str:
        return f"{scheme}://127.0.0.1:{self.port}"


@pytest.fixture
def socks_proxy():
    """A SOCKS5 proxy on 127.0.0.1; ``seen`` records the (host, port) each client asked for."""
    web = ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler)
    proxy = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Socks5Handler)
    proxy.daemon_threads = True
    proxy.upstream = web.server_address
    proxy.seen = []
    servers = (web, proxy)
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield SocksProxy(proxy.server_address[1], proxy.seen)
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()
