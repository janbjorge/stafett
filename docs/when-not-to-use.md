# When not to use Stafett

Publish this honestly. It builds trust and deflects users who would churn.

- Sustained throughput above ~10k jobs/sec → SQS, Pub/Sub, RabbitMQ, Kafka
- CPU/GPU-heavy work → dedicated workers
- Strict multi-region → Postgres write-scaling is vertical
- Already on Kafka or Temporal → if the queue *is* your system, use Kafka
- Latency-sensitive interactive paths → handle synchronously
