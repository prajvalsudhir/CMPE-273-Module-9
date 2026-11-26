"""Payment Service (port 5001).

POST /pay      charge an order. Reads X-Trace-Id, or generates one.
GET  /health   liveness check.
GET  /metrics  request counts and latency.

Set PAYMENT_DELAY_SECONDS to simulate a slow payment service.
Standard library only.
"""
import json
import os
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PAYMENT_PORT", "5001"))
DELAY = float(os.environ.get("PAYMENT_DELAY_SECONDS", "0"))

METRICS = {"requests_total": 0, "success_count": 0, "failure_count": 0,
           "total_latency_ms": 0.0}


def log(trace_id, msg, latency_ms=None):
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
    extra = f" latency_ms={latency_ms:.1f}" if latency_ms is not None else ""
    print(f"[{ts}] trace_id={trace_id} {msg}{extra}", flush=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass  # caller (Checkout) already timed out and went away

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"status": "ok", "service": "payment"})
        elif self.path == "/metrics":
            total = METRICS["requests_total"]
            avg = METRICS["total_latency_ms"] / total if total else 0.0
            self._send(200, {**METRICS,
                             "total_latency_ms": round(METRICS["total_latency_ms"], 1),
                             "avg_latency_ms": round(avg, 1)})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/pay":
            self._send(404, {"error": "not found"})
            return
        start = time.monotonic()
        trace_id = self.headers.get("X-Trace-Id") or str(uuid.uuid4())
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        METRICS["requests_total"] += 1
        log(trace_id, f"POST /pay order_id={body.get('order_id')} "
                      f"amount={body.get('amount')} delay_s={DELAY}")
        if DELAY > 0:
            time.sleep(DELAY)
        latency_ms = (time.monotonic() - start) * 1000
        METRICS["total_latency_ms"] += latency_ms
        METRICS["success_count"] += 1
        log(trace_id, "payment succeeded", latency_ms)
        self._send(200, {"status": "paid", "order_id": body.get("order_id"),
                         "transaction_id": f"txn-{trace_id[:8]}",
                         "trace_id": trace_id})


if __name__ == "__main__":
    print(f"Payment Service listening on :{PORT} (delay_s={DELAY})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
