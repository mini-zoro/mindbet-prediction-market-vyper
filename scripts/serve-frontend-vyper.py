#!/usr/bin/env python3
"""Lightweight HTTP server for the MindBet Vyper frontend.

Serves static assets directly from the repository's shared `frontend/` directory
and injects `window.MIND_BET_API_BASE` and `window.MIND_BET_ANVIL_RPC` into HTML
responses so the Vyper stack runs cleanly on dedicated ports without duplicating
frontend assets.
"""

from __future__ import annotations

import argparse
import html
import json
import mimetypes
import os
import posixpath
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit


ROOT_DIR = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIR = ROOT_DIR / "frontend"


def build_injection_script(api_base: str, anvil_rpc: str) -> bytes:
    snippet = (
        "<script>"
        f"window.MIND_BET_API_BASE={json.dumps(api_base)};"
        f"window.MIND_BET_ANVIL_RPC={json.dumps(anvil_rpc)};"
        "</script>\n"
    )
    return snippet.encode("utf-8")


def inject_html(raw: bytes, injection: bytes) -> bytes:
    marker = b"</head>"
    idx = raw.lower().find(marker)
    if idx != -1:
        return raw[:idx] + injection + raw[idx:]
    return injection + raw


def make_handler(frontend_dir: Path, api_base: str, anvil_rpc: str) -> type[BaseHTTPRequestHandler]:
    injection = build_injection_script(api_base, anvil_rpc)
    base_resolved = frontend_dir.resolve()

    class VyperFrontendHandler(BaseHTTPRequestHandler):
        def _resolve_file(self) -> Path | None:
            raw_path = urlsplit(self.path).path
            clean_path = posixpath.normpath(unquote(raw_path))
            if clean_path in ("/", ".", ""):
                rel = "index.html"
            elif clean_path in ("/market", "/market/"):
                rel = "market.html"
            elif clean_path in ("/admin", "/admin/"):
                rel = "admin.html"
            else:
                rel = clean_path.lstrip("/")

            candidate = (base_resolved / rel).resolve()
            try:
                candidate.relative_to(base_resolved)
            except ValueError:
                return None

            if candidate.is_dir():
                index_file = candidate / "index.html"
                if index_file.is_file():
                    return index_file
                return None
            if candidate.is_file():
                return candidate
            return None

        def _serve(self, send_body: bool) -> None:
            file_path = self._resolve_file()
            if file_path is None:
                body = (
                    f"<!doctype html><title>404 Not Found</title>"
                    f"<h1>404 Not Found</h1><p>{html.escape(self.path)}</p>"
                ).encode("utf-8")
                self.send_response(HTTPStatus.NOT_FOUND)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if send_body:
                    self.wfile.write(body)
                return

            content = file_path.read_bytes()
            ctype, _ = mimetypes.guess_type(str(file_path))
            if not ctype:
                ctype = "application/octet-stream"

            is_html = file_path.suffix.lower() in (".html", ".htm")
            if is_html:
                content = inject_html(content, injection)
                ctype = "text/html; charset=utf-8"

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(content)))
            if is_html:
                self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if send_body:
                self.wfile.write(content)

        def do_GET(self) -> None:  # noqa: N802
            self._serve(send_body=True)

        def do_HEAD(self) -> None:  # noqa: N802
            self._serve(send_body=False)

        def log_message(self, fmt: str, *args: object) -> None:
            sys.stdout.write(
                f"[vyper-frontend] {self.address_string()} - {fmt % args}\n"
            )
            sys.stdout.flush()

    return VyperFrontendHandler


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve MindBet Vyper frontend.")
    parser.add_argument(
        "--host",
        default=os.environ.get("VYPER_FRONTEND_HOST", "127.0.0.1"),
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("VYPER_FRONTEND_PORT", "13400")),
    )
    parser.add_argument(
        "--api-base",
        default=os.environ.get(
            "VYPER_API_BASE",
            f"http://localhost:{os.environ.get('VYPER_API_PORT', '18188')}",
        ),
    )
    parser.add_argument(
        "--anvil-rpc",
        default=os.environ.get(
            "VYPER_ANVIL_RPC",
            f"http://localhost:{os.environ.get('VYPER_ANVIL_PORT', '28545')}",
        ),
    )
    parser.add_argument(
        "--frontend-dir",
        default=str(FRONTEND_DIR),
    )
    args = parser.parse_args()

    frontend_path = Path(args.frontend_dir).resolve()
    if not frontend_path.is_dir():
        print(f"Error: Frontend directory not found: {frontend_path}", file=sys.stderr)
        return 1

    handler = make_handler(frontend_path, args.api_base, args.anvil_rpc)
    server = ReusableThreadingHTTPServer((args.host, args.port), handler)
    print(
        f"MindBet Vyper frontend serving {frontend_path} on http://{args.host}:{args.port}",
        flush=True,
    )
    print(
        f"  Injected API_BASE={args.api_base} | ANVIL_RPC={args.anvil_rpc}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
