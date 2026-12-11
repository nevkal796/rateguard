import json
import math
import time

import boto3

dynamodb = boto3.resource('dynamodb', region_name='us-east-2')  # change region if needed
table = dynamodb.Table('RateGuard2')  # match your table name

MAX_LIMIT = 1_000_000
MAX_WINDOW_SECONDS = 86_400
MAX_CLIENT_ID_LENGTH = 256
TOKEN_BUCKET_ATTEMPTS = 10


def lambda_handler(event, context):
    try:
        body = json.loads(event.get('body') or '{}')
    except json.JSONDecodeError:
        return response(400, {'error': 'Invalid JSON body'})
    if not isinstance(body, dict):
        return response(400, {'error': 'Body must be a JSON object'})

    client_id = body.get('clientId')
    algorithm = body.get('algorithm', 'sliding_window')
    limit = body.get('limit', 10)
    window_seconds = body.get('windowSeconds', 60)

    if not isinstance(client_id, str) or not 0 < len(client_id) <= MAX_CLIENT_ID_LENGTH:
        return response(400, {'error': 'clientId must be a non-empty string'})
    if not is_whole_number(limit, MAX_LIMIT):
        return response(400, {'error': f'limit must be an integer from 1 to {MAX_LIMIT}'})
    if not is_whole_number(window_seconds, MAX_WINDOW_SECONDS):
        return response(400, {
            'error': f'windowSeconds must be an integer from 1 to {MAX_WINDOW_SECONDS}'
        })

    if algorithm == 'sliding_window':
        allowed, current_count = sliding_window_check(client_id, limit, window_seconds)
    elif algorithm == 'token_bucket':
        allowed, current_count = token_bucket_check(client_id, limit, window_seconds)
    else:
        return response(400, {'error': f'Unknown algorithm: {algorithm}'})

    result = {
        'allowed': allowed,
        'clientId': client_id,
        'currentCount': current_count,
        'limit': limit,
        'algorithm': algorithm
    }
    log('RATE_CHECK', result)
    return response(200, result)


def is_whole_number(value, maximum):
    # bool is a subclass of int, so rule it out explicitly
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= maximum


def sliding_window_check(client_id, limit, window_seconds):
    """Sliding window counter.

    Counts requests in fixed buckets, then estimates the last `window_seconds`
    as the current bucket plus the share of the previous bucket that still
    overlaps. The estimate assumes the previous requests were evenly spread.
    """
    now = time.time()
    bucket = int(now // window_seconds)
    previous_share = 1 - (now % window_seconds) / window_seconds

    # The previous bucket no longer changes, so reading it separately is safe.
    previous = read_item(client_id, f'{window_seconds}#{bucket - 1}')
    carried = int(previous.get('requestCount', 0)) * previous_share

    # How many requests the current bucket may hold
    room = math.floor(limit - carried + 1e-9)
    key = {'clientId': client_id, 'windowKey': f'{window_seconds}#{bucket}'}

    if room > 0:
        try:
            result = table.update_item(
                Key=key,
                UpdateExpression='ADD requestCount :inc SET #ttl = :ttl',
                ExpressionAttributeNames={'#ttl': 'ttl'},
                ExpressionAttributeValues={
                    ':inc': 1,
                    ':ttl': (bucket + 2) * window_seconds,
                    ':room': room
                },
                # DynamoDB checks and increments in one atomic step
                ConditionExpression='attribute_not_exists(requestCount) OR requestCount < :room',
                ReturnValues='UPDATED_NEW'
            )
            count = int(result['Attributes']['requestCount'])
            return True, min(limit, math.ceil(carried) + count)
        except conditional_check_failed():
            pass

    return False, limit


def token_bucket_check(client_id, limit, window_seconds):
    """Token bucket that holds `limit` tokens and refills over `window_seconds`.

    Each write only succeeds if nobody else has written since our read
    (optimistic locking). If someone has, read again and retry.
    """
    window_key = f'bucket#{window_seconds}'

    for _ in range(TOKEN_BUCKET_ATTEMPTS):
        now = time.time()
        item = read_item(client_id, window_key)

        if item:
            elapsed = max(0.0, now - float(item['lastRefill']))
            tokens = min(limit, float(item['tokens']) + elapsed * limit / window_seconds)
        else:
            tokens = limit

        if tokens < 1:
            return False, limit
        tokens -= 1

        version = int(item.get('version', 0))
        new_item = {
            'clientId': client_id,
            'windowKey': window_key,
            'tokens': str(tokens),
            'lastRefill': str(now),
            'version': version + 1,
            'ttl': int(now) + window_seconds * 10
        }
        condition = {'ConditionExpression': 'attribute_not_exists(clientId)'}
        if item:
            condition = {
                'ConditionExpression': '#v = :seen',
                'ExpressionAttributeNames': {'#v': 'version'},
                'ExpressionAttributeValues': {':seen': version}
            }

        try:
            table.put_item(Item=new_item, **condition)
            return True, limit - math.floor(tokens)
        except conditional_check_failed():
            continue

    # Too much contention to get a clean write: reject rather than over-admit
    return False, limit


def read_item(client_id, window_key):
    return table.get_item(
        Key={'clientId': client_id, 'windowKey': window_key},
        ConsistentRead=True
    ).get('Item', {})


def conditional_check_failed():
    return table.meta.client.exceptions.ConditionalCheckFailedException


def log(event_type, data):
    print(json.dumps({
        'eventType': event_type,
        'timestamp': int(time.time()),
        **data
    }))


def response(status_code, body):
    return {
        'statusCode': status_code,
        'headers': {
            'Content-Type': 'application/json',
            'Access-Control-Allow-Origin': '*'
        },
        'body': json.dumps(body)
    }
