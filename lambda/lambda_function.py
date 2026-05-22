import boto3
import json
import time

dynamodb = boto3.resource('dynamodb', region_name='us-east-2')  # change region if needed
table = dynamodb.Table('RateGuard2')  # match your table name


def lambda_handler(event, context):
    try:
        body = json.loads(event.get('body', '{}'))
    except json.JSONDecodeError:
        return response(400, {'error': 'Invalid JSON body'})

    client_id = body.get('clientId')
    algorithm = body.get('algorithm', 'sliding_window')
    limit = int(body.get('limit', 10))
    window_seconds = int(body.get('windowSeconds', 60))

    if not client_id:
        return response(400, {'error': 'clientId is required'})

    if algorithm == 'sliding_window':
        allowed, current_count = sliding_window_check(client_id, limit, window_seconds)
    elif algorithm == 'token_bucket':
        allowed, current_count = token_bucket_check(client_id, limit, window_seconds)
    else:
        return response(400, {'error': f'Unknown algorithm: {algorithm}'})

    log('RATE_CHECK', {
        'clientId': client_id,
        'allowed': allowed,
        'algorithm': algorithm,
        'currentCount': current_count,
        'limit': limit
    })

    return response(200, {
        'allowed': allowed,
        'clientId': client_id,
        'currentCount': current_count,
        'limit': limit,
        'algorithm': algorithm
    })


def sliding_window_check(client_id, limit, window_seconds):
    now = int(time.time())
    window_bucket = now // window_seconds
    window_key = f"{client_id}#{window_bucket}"
    ttl = now + window_seconds * 2

    try:
        result = table.update_item(
            Key={
                'clientId': client_id,
                'windowKey': window_key
            },
            UpdateExpression='ADD requestCount :inc SET #ttl = :ttl',
            ExpressionAttributeNames={'#ttl': 'ttl'},
            ExpressionAttributeValues={
                ':inc': 1,
                ':ttl': ttl,
                ':limit': limit
            },
            ConditionExpression='attribute_not_exists(requestCount) OR requestCount < :limit',
            ReturnValues='UPDATED_NEW'
        )
        count = int(result['Attributes']['requestCount'])
        return True, count

    except dynamodb.meta.client.exceptions.ConditionalCheckFailedException:
        item = table.get_item(
            Key={'clientId': client_id, 'windowKey': window_key}
        ).get('Item', {})
        count = int(item.get('requestCount', limit))
        return False, count


def token_bucket_check(client_id, limit, window_seconds):
    now = int(time.time())
    refill_rate = limit / window_seconds
    window_key = f"{client_id}#bucket"

    item = table.get_item(
        Key={'clientId': client_id, 'windowKey': window_key}
    ).get('Item')

    if not item:
        tokens = limit - 1
        table.put_item(Item={
            'clientId': client_id,
            'windowKey': window_key,
            'tokens': str(tokens),
            'lastRefill': str(now),
            'ttl': now + window_seconds * 10
        })
        return True, 1

    last_refill = float(item['lastRefill'])
    tokens = float(item['tokens'])

    elapsed = now - last_refill
    tokens = min(limit, tokens + elapsed * refill_rate)

    if tokens >= 1:
        tokens -= 1
        table.update_item(
            Key={'clientId': client_id, 'windowKey': window_key},
            UpdateExpression='SET tokens = :t, lastRefill = :r, #ttl = :ttl',
            ExpressionAttributeNames={'#ttl': 'ttl'},
            ExpressionAttributeValues={
                ':t': str(tokens),
                ':r': str(now),
                ':ttl': now + window_seconds * 10
            }
        )
        used = limit - tokens
        return True, int(used)
    else:
        return False, limit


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