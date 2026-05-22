# RateGuard

A serverless distributed rate limiting API built on AWS. Any application can 
call the REST endpoint to check whether a given client is within their request 
quota — enforced atomically across distributed Lambda instances using DynamoDB 
conditional writes.

## Architecture
Client App
│
▼
API Gateway (POST /check)
│
▼
Lambda (rate check logic)
│
├── DynamoDB (distributed atomic state)
└── CloudWatch (structured logs + metrics dashboard)

## Algorithms

**Sliding Window Counter** — divides time into fixed buckets and tracks request 
counts per bucket. Strict and predictable — a client cannot exceed the limit 
within any window period.

**Token Bucket** — each client has a bucket of tokens that refills at a fixed 
rate. Allows short bursts above the average rate while enforcing a long-term 
limit.

Callers choose the algorithm per request — useful when different clients have 
different traffic patterns.

## API Usage

**Endpoint:** `POST https://c20x9iq6n4.execute-api.us-east-2.amazonaws.com/prod/check`

**Request:**
```json
{
  "clientId": "user_123",
  "algorithm": "sliding_window",
  "limit": 10,
  "windowSeconds": 60
}
```

**Response (allowed):**
```json
{
  "allowed": true,
  "clientId": "user_123",
  "currentCount": 4,
  "limit": 10,
  "algorithm": "sliding_window"
}
```

**Response (blocked):**
```json
{
  "allowed": false,
  "clientId": "user_123",
  "currentCount": 10,
  "limit": 10,
  "algorithm": "sliding_window"
}
```

## Key Engineering Decisions

**Why DynamoDB conditional writes?**
Without atomic operations, two Lambda instances checking the same client 
simultaneously could both read count=9, both increment to 10, and both write 
10 — allowing double the intended requests through. DynamoDB's 
`ConditionExpression` makes the increment and check a single atomic operation, 
preventing this race condition entirely.

**Why serverless?**
Lambda + API Gateway scales automatically with traffic — no servers to manage, 
no capacity planning. DynamoDB on-demand mode means you pay per request with 
no minimum. Total cost for this project: ~$0 on AWS free tier.

**Why two algorithms?**
Sliding window is stricter and better for APIs where consistent limits matter 
(billing, auth). Token bucket is better for bursty traffic patterns like 
search or feed APIs. Exposing both lets callers match the algorithm to their 
use case.

## Load Test Results

Tested with k6 at 100 concurrent virtual users over 2 minutes:

| Metric | Result |
|--------|--------|
| Throughput | 374 req/s |
| p50 latency | ~42ms |
| p95 latency | 79ms |
| p99 latency | <100ms |
| Total requests | 44,981 |

![k6 Load Test Results](screenshots/k6_results.png)

## CloudWatch Dashboard

Real-time monitoring across 4 panels: Lambda invocations, errors, 
p50/p95/p99 duration, and DynamoDB consumed write units.

![CloudWatch Dashboard](screenshots/cloudwatch_dashboard.png)

## Stack

- **Compute:** AWS Lambda (Python 3.12)
- **Database:** AWS DynamoDB (on-demand)
- **API:** AWS API Gateway (HTTP API)
- **Observability:** AWS CloudWatch (logs + dashboard)
- **Load Testing:** k6