"""Runs the Lambda against a simulated DynamoDB (moto). No AWS account needed."""
import importlib
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'lambda'))


class Clock:
    def __init__(self):
        self.now = 600.0  # start of a 60 second window

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(time, 'time', c)
    return c


@pytest.fixture
def app(monkeypatch):
    for name in ('AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY'):
        monkeypatch.setenv(name, 'testing')
    with mock_aws():
        boto3.client('dynamodb', region_name='us-east-2').create_table(
            TableName='RateGuard2',
            KeySchema=[{'AttributeName': 'clientId', 'KeyType': 'HASH'},
                       {'AttributeName': 'windowKey', 'KeyType': 'RANGE'}],
            AttributeDefinitions=[{'AttributeName': 'clientId', 'AttributeType': 'S'},
                                  {'AttributeName': 'windowKey', 'AttributeType': 'S'}],
            BillingMode='PAY_PER_REQUEST',
        )
        import lambda_function
        yield importlib.reload(lambda_function)


def call(app, **body):
    result = app.lambda_handler({'body': json.dumps(body)}, None)
    return result['statusCode'], json.loads(result['body'])


def allowed(app, algorithm, times, client='c', limit=10):
    return sum(
        call(app, clientId=client, algorithm=algorithm,
             limit=limit, windowSeconds=60)[1]['allowed']
        for _ in range(times)
    )


@pytest.mark.parametrize('algorithm', ['sliding_window', 'token_bucket'])
def test_stops_at_the_limit(app, clock, algorithm):
    assert allowed(app, algorithm, 15) == 10


def test_no_double_burst_at_window_boundary(app, clock):
    clock.now = 659.0
    assert allowed(app, 'sliding_window', 10) == 10
    clock.now = 660.0
    assert allowed(app, 'sliding_window', 10) == 0


def test_window_frees_up_gradually(app, clock):
    assert allowed(app, 'sliding_window', 10) == 10
    clock.now = 690.0  # halfway into the next window, half the old requests still count
    assert allowed(app, 'sliding_window', 10) == 5


def test_token_bucket_refills(app, clock):
    assert allowed(app, 'token_bucket', 10) == 10
    clock.now += 30
    assert allowed(app, 'token_bucket', 10) == 5


@pytest.mark.parametrize('algorithm', ['sliding_window', 'token_bucket'])
@pytest.mark.parametrize('already_used', [0, 5])
def test_simultaneous_requests_cannot_exceed_limit(app, clock, monkeypatch,
                                                   algorithm, already_used):
    allowed(app, algorithm, already_used)

    # moto is not thread safe, so each database call is locked on its own. The
    # pause after a read lets other requests slip in between read and write.
    lock = threading.Lock()

    def wrap(real, pause):
        def inner(*args, **kwargs):
            with lock:
                out = real(*args, **kwargs)
            time.sleep(pause)
            return out
        return inner

    for name, pause in (('get_item', 0.02), ('put_item', 0), ('update_item', 0)):
        monkeypatch.setattr(app.table, name, wrap(getattr(app.table, name), pause))

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(lambda _: allowed(app, algorithm, 1), range(20)))

    assert sum(results) <= 10 - already_used
    assert sum(results) >= 1


@pytest.mark.parametrize('body', [
    {'clientId': 'c', 'limit': 'abc'},
    {'clientId': 'c', 'limit': 0},
    {'clientId': 'c', 'windowSeconds': 0},
    {'clientId': 'c', 'windowSeconds': -5},
    {'clientId': 'c', 'limit': True},
    {'clientId': 123},
    {},
])
def test_bad_input_is_a_400(app, clock, body):
    assert call(app, **body)[0] == 400


@pytest.mark.parametrize('raw', [None, 'not json', '[1, 2]'])
def test_bad_body_is_a_400(app, clock, raw):
    assert app.lambda_handler({'body': raw}, None)['statusCode'] == 400
