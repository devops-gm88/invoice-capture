"""Offline by construction: no network library is imported, no socket is opened."""
from __future__ import annotations

import ast
import socket
import unittest

from invoicecapture import cli
from tests.support import ROOT, FIXTURES, fresh_dir

FORBIDDEN = {
    "socket", "ssl", "http", "urllib", "ftplib", "smtplib", "telnetlib",
    "xmlrpc", "requests", "httpx", "aiohttp", "openai", "boto3",
}


class SourceScanTests(unittest.TestCase):
    def test_no_network_library_is_imported_anywhere_in_the_package(self) -> None:
        found = []
        for path in sorted((ROOT / "invoicecapture").glob("*.py")):
            tree = ast.parse(path.read_text(), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                else:
                    continue
                for name in names:
                    root = name.split(".")[0]
                    if root in FORBIDDEN:
                        found.append(f"{path.name}: {name}")
        self.assertEqual(found, [])

    def test_the_cli_module_exposes_no_online_switch(self) -> None:
        parser = cli.build_parser()
        flags = {action.dest for action in parser._actions}
        self.assertIn("offline", flags)
        self.assertNotIn("upload", flags)


class SocketBlockedTests(unittest.TestCase):
    def test_a_valid_invoice_files_with_sockets_disabled(self) -> None:
        original_socket = socket.socket
        original_connect = socket.create_connection
        original_lookup = socket.getaddrinfo

        def refuse(*args: object, **kwargs: object):
            raise AssertionError("the pipeline opened a socket")

        class NoSocket(original_socket):
            def connect(self, *args: object, **kwargs: object):  # noqa: D401
                refuse()

        socket.socket = NoSocket  # type: ignore[assignment]
        socket.create_connection = refuse  # type: ignore[assignment]
        socket.getaddrinfo = refuse  # type: ignore[assignment]
        try:
            clean = fresh_dir()
            import shutil
            shutil.copy(FIXTURES / "01-halton-property.pdf", clean / "one.pdf")
            queue = cli.run([str(clean)], out=fresh_dir())
        finally:
            socket.socket = original_socket
            socket.create_connection = original_connect
            socket.getaddrinfo = original_lookup
        self.assertEqual(queue["summary"]["filed"], 1)


if __name__ == "__main__":
    unittest.main()
