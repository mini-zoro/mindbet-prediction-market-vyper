#!/usr/bin/env python3
"""Lightweight HTTP + same-origin API & RPC proxy server for the MindBet Vyper frontend.

Serves static assets directly from the repository's shared `frontend/` directory,
injects same-origin `window.MIND_BET_API_BASE` and `window.MIND_BET_ANVIL_RPC`
globals into HTML responses, and proxies `/api/*`, `/healthz`, and `/rpc` so
browser requests never hit CORS or IPv4/IPv6 `localhost` mismatch issues.
"""

from __future__ import annotations

import argparse
import html
import json
import mimetypes
import os
import posixpath
import sys
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit


ROOT_DIR = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIR = ROOT_DIR / "frontend"

HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
}


def build_injection_script() -> bytes:
    snippet = (
        "<script>"
        "window.MIND_BET_API_BASE=window.location.origin;"
        'window.MIND_BET_ANVIL_RPC=window.location.origin+"/rpc";'
        "</script>\n"
    )
    return snippet.encode("utf-8")


def inject_html(raw: bytes, injection: bytes) -> bytes:
    marker = b"</head>"
    idx = raw.lower().find(marker)
    if idx != -1:
        return raw[:idx] + injection + raw[idx:]
    return injection + raw


def make_handler(
    frontend_dir: Path, api_base: str, anvil_rpc: str
) -> type[BaseHTTPRequestHandler]:
    injection = build_injection_script()
    base_resolved = frontend_dir.resolve()
    upstream_api = api_base.rstrip("/")
    upstream_rpc = anvil_rpc.rstrip("/")

    class VyperFrontendHandler(BaseHTTPRequestHandler):
        def _safe_write(self, data: bytes) -> None:
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _safe_end_headers(self) -> bool:
            try:
                self.end_headers()
                return True
            except (BrokenPipeError, ConnectionResetError):
                return False

        def _is_api_path(self) -> bool:
            path = urlsplit(self.path).path
            return path == "/healthz" or path.startswith("/api/")

        def _is_rpc_path(self) -> bool:
            path = urlsplit(self.path).path
            return path == "/rpc" or path == "/rpc/"

        def _proxy(self, method: str, target_url: str, label: str) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(length) if length > 0 else None

            headers: dict[str, str] = {}
            for key, value in self.headers.items():
                low = key.lower()
                if low not in HOP_BY_HOP_HEADERS and low != "origin":
                    headers[key] = value

            req = urllib.request.Request(
                target_url,
                data=body,
                headers=headers,
                method=method,
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    resp_body = resp.read()
                    status = resp.status
                    resp_headers = list(resp.getheaders())
            except urllib.error.HTTPError as err:
                resp_body = err.read()
                status = err.code
                resp_headers = list(err.headers.items())
            except Exception as exc:  # noqa: BLE001
                err_body = json.dumps({"error": f"Vyper {label} proxy error: {exc}"}).encode("utf-8")
                self.send_response(HTTPStatus.BAD_GATEWAY)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err_body)))
                if self._safe_end_headers() and method != "HEAD":
                    self._safe_write(err_body)
                return

            self.send_response(status)
            for key, value in resp_headers:
                low = key.lower()
                if low in HOP_BY_HOP_HEADERS or low.startswith("access-control-"):
                    continue
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(resp_body)))
            if self._safe_end_headers() and method != "HEAD":
                self._safe_write(resp_body)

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
                if self._safe_end_headers() and send_body:
                    self._safe_write(body)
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
            if self._safe_end_headers() and send_body:
                self._safe_write(content)

        def do_GET(self) -> None:  # noqa: N802
            if self._is_api_path():
                self._proxy("GET", f"{upstream_api}{self.path}", "API")
                return
            self._serve(send_body=True)

        def do_HEAD(self) -> None:  # noqa: N802
            if self._is_api_path():
                self._proxy("HEAD", f"{upstream_api}{self.path}", "API")
                return
            self._serve(send_body=False)

        def do_POST(self) -> None:  # noqa: N802
            if self._is_rpc_path():
                self._proxy("POST", upstream_rpc, "Anvil RPC")
                return
            if self._is_api_path():
                self._proxy("POST", f"{upstream_api}{self.path}", "API")
                return
            self.send_error(HTTPStatus.METHOD_NOT_ALLOWED)

        def do_PUT(self) -> None:  # noqa: N802
            if self._is_api_path():
                self._proxy("PUT", f"{upstream_api}{self.path}", "API")
                return
            self.send_error(HTTPStatus.METHOD_NOT_ALLOWED)

        def do_PATCH(self) -> None:  # noqa: N802
            if self._is_api_path():
                self._proxy("PATCH", f"{upstream_api}{self.path}", "API")
                return
            self.send_error(HTTPStatus.METHOD_NOT_ALLOWED)

        def do_DELETE(self) -> None:  # noqa: N802
            if self._is_api_path():
                self._proxy("DELETE", f"{upstream_api}{self.path}", "API")
                return
            self.send_error(HTTPStatus.METHOD_NOT_ALLOWED)

        def do_OPTIONS(self) -> None:  # noqa: N802
            if self._is_api_path():
                self._proxy("OPTIONS", f"{upstream_api}{self.path}", "API")
                return
            self.send_response(HTTPStatus.NO_CONTENT)
            self._safe_end_headers()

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
            f"http://127.0.0.1:{os.environ.get('VYPER_API_PORT', '18188')}",
        ),
    )
    parser.add_argument(
        "--anvil-rpc",
        default=os.environ.get(
            "VYPER_ANVIL_RPC",
            f"http://127.0.0.1:{os.environ.get('VYPER_ANVIL_PORT', '28545')}",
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
        f"  Same-origin proxies: /api/* -> {args.api_base} | /rpc -> {args.anvil_rpc}",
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
