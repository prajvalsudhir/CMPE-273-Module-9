"""Checkout Service (port 5000).

POST /checkout  process an order by calling the Payment Service.
GET  /health    liveness check.
GET  /metrics   request counts and latency.

A fresh trace ID is generated per checkout and sent to Payment
as X-Trace-Id, so one request can be followed across both services.
Payment timeout defaults to 2s (PAYMENT_TIMEOUT_SECONDS).
Standard library only.
"""
import json
import os
import time
import urllib.request
import urllib.error
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("CHECKOUT_PORT", "5000"))
PAYMENT_URL = os.environ.get("PAYMENT_URL", "http://127.0.0.1:5001/pay")
TIMEOUT = float(os.environ.get("PAYMENT_TIMEOUT_SECONDS", "2"))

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
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"status": "ok", "service": "checkout"})
        elif self.path == "/metrics":
            total = METRICS["requests_total"]
            avg = METRICS["total_latency_ms"] / total if total else 0.0
            self._send(200, {**METRICS,
                             "total_latency_ms": round(METRICS["total_latency_ms"], 1),
                             "avg_latency_ms": round(avg, 1)})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/checkout":
            self._send(404, {"error": "not found"})
            return
        start = time.monotonic()
        trace_id = str(uuid.uuid4())
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        METRICS["requests_total"] += 1
        log(trace_id, f"POST /checkout order_id={body.get('order_id')} "
                      f"amount={body.get('amount')}")
        req = urllib.request.Request(
            PAYMENT_URL, data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json",
                     "X-Trace-Id": trace_id}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                pay = json.loads(resp.read())
            latency_ms = (time.monotonic() - start) * 1000
            METRICS["total_latency_ms"] += latency_ms
            METRICS["success_count"] += 1
            log(trace_id, "checkout succeeded "
                  f"transaction_id={pay.get('transaction_id')}", latency_ms)
            self._send(200, {"status": "order_placed",
                             "order_id": body.get("order_id"),
                             "transaction_id": pay.get("transaction_id"),
                             "trace_id": trace_id})
        except (TimeoutError, urllib.error.URLError, OSError) as e:
            latency_ms = (time.monotonic() - start) * 1000
            METRICS["total_latency_ms"] += latency_ms
            METRICS["failure_count"] += 1
            reason = getattr(e, "reason", e)
            is_timeout = isinstance(e, TimeoutError) or \
                isinstance(reason, TimeoutError) or "timed out" in str(e)
            reason = "timeout" if is_timeout else str(reason)
            log(trace_id, f"ERROR payment failed reason={reason}", latency_ms)
            self._send(504 if is_timeout else 502,
                       {"status": "payment_timeout" if is_timeout else "payment_error",
                        "error": reason, "trace_id": trace_id})


if __name__ == "__main__":
    print(f"Checkout Service listening on :{PORT} "
          f"(payment={PAYMENT_URL} timeout_s={TIMEOUT})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
