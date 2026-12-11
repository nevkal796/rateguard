import http from 'k6/http';
import { check, sleep } from 'k6';

if (!__ENV.URL) {
  throw new Error('Set the endpoint: k6 run -e URL=https://YOUR-API/prod/check');
}

export const options = {
  stages: [
    { duration: '30s', target: 50 },
    { duration: '1m', target: 100 },
    { duration: '30s', target: 0 },
  ],
  // Fail the run if requests error, so latency is never reported for a broken test
  thresholds: {
    http_req_failed: ['rate<0.01'],
    checks: ['rate>0.99'],
  },
};

export default function () {
  const payload = JSON.stringify({
    clientId: `user_${Math.floor(Math.random() * 50)}`,
    algorithm: Math.random() < 0.5 ? 'sliding_window' : 'token_bucket',
    limit: 100, // low enough that some requests get blocked
    windowSeconds: 60,
  });

  const res = http.post(__ENV.URL, payload, {
    headers: { 'Content-Type': 'application/json' },
  });

  check(res, {
    'status is 200': (r) => r.status === 200,
    'has a decision': (r) =>
      r.status === 200 && typeof r.json('allowed') === 'boolean',
  });

  sleep(0.1);
}
