import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
KEY = "walk-c8-standin-key"
WARNING = "OpenRouter out of credit or rate-limited, retrying in 59 min — grouping, interest, content-type and injection checks paused"
SERVICES = {"services": [
    {"name": "openrouter", "roles": ["light"], "state": "closed", "failure_count": 0, "opened_at": None, "recovery_in_seconds": None, "provider": "OpenRouter", "paused": "summaries"},
    {"name": "kind", "roles": ["kind"], "state": "open", "failure_count": 3, "opened_at": "2026-12-13T18:00:00+00:00", "recovery_in_seconds": 3540, "provider": "OpenRouter", "paused": "grouping, interest, content-type and injection checks"},
    {"name": "claude", "roles": ["compile", "condense"], "state": "closed", "failure_count": 0, "opened_at": None, "recovery_in_seconds": None, "provider": "Anthropic", "paused": "interest-question updates; story write-ups"},
], "warnings": [WARNING]}
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        ok = self.headers.get("X-API-Key") == KEY
        sys.stderr.write(f"GET {self.path} key={'ok' if ok else 'BAD'}\n"); sys.stderr.flush()
        if not ok:
            self.send_response(403); self.end_headers(); return
        if self.path.startswith("/api/entries"):
            body = {"success": True, "message": "ok", "data": {"items": [], "total": 0}}
        elif self.path.startswith("/api/services"):
            body = {"success": True, "message": "1 of 3 service(s) not closed", "data": SERVICES}
        else:
            self.send_response(404); self.end_headers(); return
        b = json.dumps(body).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass
HTTPServer(("127.0.0.1", 18990), H).serve_forever()
