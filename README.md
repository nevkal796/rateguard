# RateGuard

A serverless rate limiting API built on AWS. An application calls the REST
endpoint to check whether a client is within its request quota. State lives in
DynamoDB, and conditional writes keep concurrent Lambda instances from admitting
more requests than allowed.

## Architecture

```
Client app
   │
   ▼
API Gateway (POST /check)
   │
   ▼
Lambda (rate check logic)
   ├── DynamoDB (shared state)
   └── CloudWatch (structured logs, metrics dashboard)
```

## Algorithms

Callers choose one per request.

**Sliding window counter** counts requests in fixed buckets and estimates the
last `windowSeconds` as the current bucket plus the share of the previous bucket
that still overlaps. This stops the double burst a plain fixed window allows at
a boundary. It is an estimate: it assumes the previous bucket's requests were
evenly spread.

**Token bucket** holds up to `limit` tokens and refills over `windowSeconds`. It
allows short bursts while enforcing a long-term average.

## API

`POST /check`

```json
{
  "clientId": "user_123",
  "algorithm": "sliding_window",
  "limit": 10,
  "windowSeconds": 60
}
```

```json
{
  "allowed": true,
  "clientId": "user_123",
  "currentCount": 4,
  "limit": 10,
  "algorithm": "sliding_window"
}
```

Invalid input returns `400`. A blocked request returns `200` with
`"allowed": false`.

## Concurrency

Two Lambda instances can read the same count at the same moment and both let a
request through.

- **Sliding window:** the increment and the limit check are one conditional
  `UpdateItem`.
- **Token bucket:** each item has a version number. A write succeeds only if the
  version is unchanged since the read, otherwise the Lambda reads again and
  retries. After 10 attempts it rejects the request.

## Tests

The tests run against a simulated DynamoDB, so no AWS account is needed.

```bash
pip install -r requirements-dev.txt
pytest tests
```

## Deploying

- Lambda: Python 3.12, `lambda/lambda_function.py`
- DynamoDB table `RateGuard2`: partition key `clientId` (string), sort key
  `windowKey` (string), TTL enabled on `ttl`
- Lambda role: `dynamodb:GetItem`, `PutItem`, `UpdateItem` on that table
- API Gateway: HTTP API with `POST /check`

## Load testing

```bash
k6 run -e URL=https://YOUR-API/prod/check load_tests/load_test.js
```

No results are published yet. An earlier run had most requests fail, so its
latency and throughput figures have been removed until the test is rerun.

## Monitoring

The CloudWatch dashboard (`dashboard/dashboard.json`) shows Lambda invocations,
errors, duration percentiles and DynamoDB write units.

![CloudWatch dashboard](screenshots/Dashboard.png)

## Known limitations

- No authentication. Any caller can check any `clientId` and choose its own
  `limit`, so this is only suitable behind a trusted service.
- A single very busy `clientId` puts all its traffic on one DynamoDB partition.
