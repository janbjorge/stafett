"""A webhook receiver that verifies Stafett's signature before trusting a body.

Port 9000, any path. A valid delivery gets 204 and is logged; anything else
gets 401. Deliveries are at-least-once: dedupe on the webhook-id header.
"""

import os
from http.server import BaseHTTPRequestHandler, HTTPServer

from standardwebhooks import Webhook, WebhookVerificationError

webhook = Webhook(os.environ["STAFETT_SIGNING_SECRET"])


class Receiver(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        try:
            payload = webhook.verify(body, dict(self.headers))
        except WebhookVerificationError:
            self.send_response(401)
            self.end_headers()
            print("rejected: bad signature", flush=True)
            return
        self.send_response(204)
        self.end_headers()
        print(f"verified {self.headers['webhook-id']}: {payload}", flush=True)


HTTPServer(("0.0.0.0", 9000), Receiver).serve_forever()
