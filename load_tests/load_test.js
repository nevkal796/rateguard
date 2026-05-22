import http from 'k6/http';
import { check, sleep } from 'k6';

export const options = {
  stages: [
    { duration: '30s', target: 50 },
    { duration: '1m', target: 100 },
    { duration: '30s', target: 0 },
  ],
};

export default function () {
  const payload = JSON.stringify({
    clientId: `user_${Math.floor(Math.random() * 50)}`,
    algorithm: 'sliding_window',
    limit: 10000,
    windowSeconds: 60,
  });

  const res = http.post(
    'https://c20x9iq6n4.execute-api.us-east-2.amazonaws.com/prod/check',
    payload,
    { headers: { 'Content-Type': 'application/json' } }
  );

  check(res, {
  'status is 200': (r) => r.status === 200,
  'response is valid': (r) => JSON.parse(r.body).hasOwnProperty('allowed'),
  'not a server error': (r) => r.status !== 500,
});

  sleep(0.1);
}