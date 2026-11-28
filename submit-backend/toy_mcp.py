#!/usr/bin/env python3
"""Throwaway toy MCP endpoint for the submit-system end-to-end proof.
Stdlib only. Answers initialize + tools/list with two toy tools.
GET returns 405 (SSE probe records error-405, which is harmless).
Listens on 0.0.0.0:8011. NOT part of the product — delete after proof.
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOOLS = [
    {"name": "toy_hello", "description": "Says hello from the toy server.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "toy_time", "description": "Tells the time on the toy server.",
     "inputSchema": {"type": "object", "properties": {}}},
]


class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(fmt % args, flush=True)

    def _json(self, code, obj, extra=None):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.send_response(405)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            req = {}
        method = req.get("method") or ""
        rid = req.get("id")
        if method == "initialize":
            self._json(200, {
                "jsonrpc": "2.0", "id": rid,
                "result": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "toy-proof-server",
                                   "version": "0.1.0"},
                }}, extra={"Mcp-Session-Id": "toy-session-1"})
        elif method.startswith("notifications/"):
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif method == "tools/list":
            self._json(200, {"jsonrpc": "2.0", "id": rid,
                             "result": {"tools": TOOLS}})
        elif method == "ping":
            self._json(200, {"jsonrpc": "2.0", "id": rid, "result": {}})
        else:
            self._json(200, {"jsonrpc": "2.0", "id": rid,
                             "error": {"code": -32601,
                                       "message": "method not found"}})


if __name__ == "__main__":
    print("toy MCP on 0.0.0.0:8011", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8011), H).serve_forever()
