"""Маленький помощник для скриншотов инструкций (10.12.2026): Microsoft Edge без окна + протокол DevTools.

Без сторонних библиотек: свой простейший WebSocket-клиент (стандартная библиотека Python). Edge есть на любой
Windows 10 / 11. Ничего из интернета не берётся: Edge открывает только CRM на этом компьютере (127.0.0.1).
"""
import base64
import json
import os
import socket
import struct
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

EDGE = [Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")]


class WS:
    """WebSocket-клиент ровно настолько, насколько нужно для DevTools (текстовые кадры, без расширений)."""

    def __init__(self, url: str):
        assert url.startswith("ws://")
        hostport, path = url[5:].split("/", 1)
        host, port = hostport.split(":")
        self.s = socket.create_connection((host, int(port)), timeout=120)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.s.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            head += self.s.recv(1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise RuntimeError("DevTools: не открылось соединение: " + head.decode(errors="replace"))

    def _recv_exact(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self.s.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("DevTools: соединение закрыто")
            buf += chunk
        return bytes(buf)

    def send(self, text: str):
        data = text.encode()
        head = bytearray([0x81])
        n = len(data)
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        mask = os.urandom(4)
        head += mask
        self.s.sendall(bytes(head) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self) -> str:
        parts = []
        while True:
            b1, b2 = self._recv_exact(2)
            fin, op = b1 & 0x80, b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._recv_exact(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._recv_exact(8))[0]
            payload = self._recv_exact(n)
            if op == 0x9:      # ping → pong
                continue
            if op == 0x8:
                raise ConnectionError("DevTools: закрыто")
            parts.append(payload)
            if fin:
                return b"".join(parts).decode()


class Browser:
    def __init__(self, width=1280, height=800, scale=1.5, port=9333):
        self.dir = tempfile.mkdtemp(prefix="crm-instr-edge-")
        edge = next(e for e in EDGE if e.exists())
        self.proc = subprocess.Popen([str(edge), "--headless=new", f"--remote-debugging-port={port}",
                                      f"--user-data-dir={self.dir}", "--no-first-run", "--disable-extensions",
                                      "--hide-scrollbars", "--lang=ru-RU", "about:blank"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2))
                page = next(p for p in pages if p.get("type") == "page")
                break
            except Exception:
                time.sleep(0.2)
        else:
            raise RuntimeError("Edge не запустился")
        self.ws = WS(page["webSocketDebuggerUrl"])
        self.n = 0
        self.call("Page.enable")
        self.call("Runtime.enable")
        self.size(width, height, scale)

    def call(self, method: str, **params):
        self.n += 1
        my = self.n
        self.ws.send(json.dumps({"id": my, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == my:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def size(self, width: int, height: int, scale: float = 1.5, mobile: bool = False):
        self.w, self.h = width, height
        self.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=scale,
                  mobile=mobile)

    def js(self, expr: str):
        r = self.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if r.get("exceptionDetails"):
            raise RuntimeError(f"JS: {r['exceptionDetails'].get('exception', {}).get('description') or r['exceptionDetails']}")
        return r.get("result", {}).get("value")

    def goto(self, url: str, wait: float = 0.6):
        self.call("Page.navigate", url=url)
        for _ in range(150):
            time.sleep(0.1)
            if self.js("document.readyState") == "complete":
                break
        time.sleep(wait)

    def shot(self, path: Path, clip: dict | None = None, full: bool = False):
        params = {"format": "png", "captureBeyondViewport": bool(full or clip)}
        if clip:
            params["clip"] = {**clip, "scale": 1}
        elif full:
            h = self.js("Math.ceil(document.documentElement.scrollHeight)")
            params["clip"] = {"x": 0, "y": 0, "width": self.w, "height": h, "scale": 1}
        data = self.call("Page.captureScreenshot", **params)["data"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(data))

    def close(self):
        try:
            self.call("Browser.close")
        except Exception:
            pass
        try:
            self.proc.wait(10)
        except Exception:
            self.proc.kill()
