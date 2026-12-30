#!/usr/bin/env python3
"""Krita-free tests for SVG preparation and the bridge's safety behaviour.

python test_fork.py
"""

import importlib.util
import os
import socket
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mcp_server  # noqa: E402
import svgprep  # noqa: E402

SVG = "{http://www.w3.org/2000/svg}"
ROOT = '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"'


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


httpserver = _load("fork_httpserver", HERE / "pykrita" / "krita_mcp" / "httpserver.py")


class SvgPrepTest(unittest.TestCase):
    def test_use_of_a_symbol_becomes_scaled_content(self):
        out, changed = svgprep.prepare(
            ROOT + '><defs><symbol id="icon" viewBox="0 0 10 10">'
            '<rect id="r" width="10" height="10"/></symbol></defs>'
            '<use id="a" href="#icon" x="20" y="30" width="40" height="40"/>'
            '<use id="b" href="#icon" x="80" y="0" width="20" height="20"/>'
            "</svg>"
        )
        root = ET.fromstring(out)
        self.assertTrue(changed)
        self.assertEqual(root.findall(".//" + SVG + "use"), [])
        self.assertEqual(root.findall(".//" + SVG + "symbol"), [])
        first, second = root.findall(SVG + "g")
        self.assertEqual(first.get("id"), "a")
        self.assertEqual(first.get("transform"), "translate(20,30)")
        self.assertEqual(first[0].get("transform"), "translate(0,0) scale(4,4)")
        self.assertEqual(len(second.findall(".//" + SVG + "rect")), 1)
        self.assertEqual([e.get("id") for e in root.iter() if e.get("id")], ["a", "b"])

    def test_a_use_cycle_terminates(self):
        out, _ = svgprep.prepare(
            ROOT + '><defs><g id="a"><use href="#b"/></g>'
            '<g id="b"><use href="#a"/></g></defs><use href="#a"/></svg>'
        )
        self.assertIn("<", out)

    def test_inherited_font_reaches_text_and_own_values_win(self):
        out, changed = svgprep.prepare(
            ROOT + ' font-family="Segoe UI"><g style="font-size: 20px; '
            'font-weight: bold"><text x="1" y="2">a</text>'
            '<text x="1" y="9" style="font-size:8px" font-weight="normal">b'
            "</text></g></svg>"
        )
        first, second = ET.fromstring(out).iter(SVG + "text")
        self.assertTrue(changed)
        self.assertEqual(first.get("font-family"), "Segoe UI")
        self.assertEqual(first.get("font-size"), "20px")
        self.assertEqual(first.get("font-weight"), "bold")
        self.assertIsNone(second.get("font-size"))
        self.assertEqual(second.get("font-weight"), "normal")

    def test_viewbox_only_root_gets_a_size(self):
        out, _ = svgprep.prepare(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 725"/>'
        )
        root = ET.fromstring(out)
        self.assertEqual((root.get("width"), root.get("height")), ("960", "725"))

    def test_plain_svg_is_returned_verbatim(self):
        source = ROOT + '><!-- keep --><rect width="1" height="1"/></svg>'
        self.assertEqual(svgprep.prepare(source), (source, False))

    def test_non_svg_is_refused(self):
        for source in ("<html/>", "not xml"):
            with self.assertRaises(ValueError):
                svgprep.prepare(source)


class BridgeHttpTest(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.TemporaryDirectory()
        patcher = mock.patch.dict(os.environ, {"KRITA_MCP_STATE_DIR": self.state.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.state.cleanup)
        self.bridge = httpserver.Bridge(
            None, None, lambda name: 5, "test", "test", lambda: ["op"]
        )
        self.port = self.bridge.start(19700)
        self.addCleanup(self.bridge.stop)

    def exchange(self, request):
        with socket.create_connection(("127.0.0.1", self.port), 5) as sock:
            sock.sendall(request)
            sock.settimeout(1)
            received = b""
            try:
                while True:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    received += chunk
            except OSError:
                pass
        return received

    def health(self, token):
        return self.exchange(
            "GET /health HTTP/1.1\r\nHost: x\r\nX-Krita-MCP-Token: {0}\r\n"
            "Connection: close\r\n\r\n".format(token).encode()
        )

    def test_health_needs_the_token(self):
        self.assertIn(b" 401 ", self.health("wrong").split(b"\r\n")[0])
        self.assertNotIn(b"operations", self.health("wrong"))
        self.assertIn(b'"operations"', self.health(self.bridge.token))

    def test_rejected_body_is_never_read_as_a_second_request(self):
        smuggled = (
            "GET /health HTTP/1.1\r\nHost: x\r\nX-Krita-MCP-Token: {0}\r\n\r\n".format(
                self.bridge.token
            )
        ).encode()
        for head in (b"POST /nope HTTP/1.1\r\n", b"POST /rpc HTTP/1.1\r\n"):
            reply = self.exchange(
                head
                + b"Host: x\r\nContent-Length: "
                + str(len(smuggled)).encode()
                + b"\r\n\r\n"
                + smuggled
            )
            self.assertEqual(reply.count(b"HTTP/1.1 "), 1, reply)
            self.assertIn(b"Connection: close", reply)

    def test_token_file_is_owner_only(self):
        path = httpserver.info_file_path()
        if sys.platform != "win32":
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            return
        listing = subprocess.run(
            ["icacls", path], capture_output=True, text=True
        ).stdout
        entries = [
            line.replace(path, "").strip()
            for line in listing.splitlines()
            if ":(" in line
        ]
        self.assertEqual(len(entries), 2, listing)
        self.assertNotIn("(I)", listing)
        self.assertIn('"port"', Path(path).read_text(encoding="utf-8"))


class ClientDeliveryTest(unittest.TestCase):
    def test_a_delivered_request_is_not_sent_again(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(2)
        seen = []

        def drop():
            try:
                while True:
                    conn, _ = listener.accept()
                    seen.append(conn.recv(65536))
                    conn.close()
            except OSError:
                pass

        thread = threading.Thread(target=drop)
        thread.start()
        env = {"KRITA_MCP_PORT": str(listener.getsockname()[1]), "KRITA_MCP_TOKEN": "t"}
        with mock.patch.dict(os.environ, env):
            with self.assertRaises(mcp_server.BridgeError) as caught:
                mcp_server.BridgeClient().call("draw", {}, timeout=1)
        thread.join()
        listener.close()
        self.assertEqual(caught.exception.kind, "interrupted")
        self.assertEqual(len(seen), 1)


class CancelledJobTest(unittest.TestCase):
    def setUp(self):
        self.queued = []
        queued = self.queued

        class Signal(object):
            def __set_name__(self, owner, name):
                pass

            def __get__(self, instance, owner):
                return types.SimpleNamespace(
                    connect=lambda *a: None, emit=queued.append
                )

        package = types.ModuleType("fork_pkg")
        package.__path__ = []
        compat = types.ModuleType("fork_pkg.compat")
        compat.QObject = type(
            "QObject", (), {"__init__": lambda self, parent=None: None}
        )
        compat.QtCompat = types.SimpleNamespace(QueuedConnection=None)
        compat.QTimer = None
        compat.pyqtSignal = lambda *a: Signal()
        sys.modules.update({"fork_pkg": package, "fork_pkg.compat": compat})
        self.module = _load(
            "fork_pkg.mainthread", HERE / "pykrita" / "krita_mcp" / "mainthread.py"
        )

    def test_a_job_that_timed_out_before_starting_never_runs(self):
        invoker = self.module.MainThreadInvoker()
        ran = []
        caught = []

        def worker():
            try:
                invoker.call(lambda: ran.append(1), timeout=0.05)
            except self.module.MainThreadTimeout as exc:
                caught.append(str(exc))

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
        invoker._execute(self.queued[0])  # the GUI thread catches up later
        self.assertEqual(ran, [])
        self.assertIn("will not run", caught[0])


class LocalToolGuardTest(unittest.TestCase):
    def test_render_refuses_to_replace_an_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp, "a.svg")
            source.write_text(ROOT + "/>", encoding="utf-8")
            target = Path(tmp, "a.png")
            target.write_bytes(b"precious")
            with self.assertRaises(mcp_server.BridgeError) as caught:
                mcp_server.call_action(
                    "render", {"input": str(source), "outputs": [str(target)]}
                )
            self.assertEqual(caught.exception.kind, "exists")
            self.assertEqual(target.read_bytes(), b"precious")

    def test_add_svg_takes_exactly_one_source(self):
        for arguments in ({}, {"svg": "<svg/>", "path": "x.svg"}):
            with self.assertRaises(mcp_server.BridgeError) as caught:
                mcp_server.call_action("add_svg", arguments)
            self.assertEqual(caught.exception.kind, "invalid_request")


if __name__ == "__main__":
    unittest.main()
