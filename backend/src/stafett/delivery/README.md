Delivery engine.

- worker.py   pulls due jobs, POSTs to the caller's callback URL
- retry.py    exponential backoff, max attempts
- signing.py  HMAC — implement the Standard Webhooks spec, do not invent one
- dlq.py      dead-letter queue + replay
