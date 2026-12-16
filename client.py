import random
import httpx
import time
import uuid

RETRY_STATUS_CODE={429,500,502,503,504}
MAX_ATTEMPT=4
BASE_DELAY=0.5
MAX_DELAY=8
RETRY_AFTER_CAP=30

def retry_after_seconds(resp):
    value=resp.headers.get("Retry-After")
    if value is None:
        return None
    try:
        return min(float(value),RETRY_AFTER_CAP)
    except ValueError:
        return None
def _backoff(attempt):
    ceiling=min(BASE_DELAY*(2**attempt),MAX_DELAY)
    return random.uniform(0,ceiling)
def request_with_retries(client,method,url,*,json=None,headers=None,sleep=time.sleep):
    headers=dict(headers or {})
    if method.upper()=="POST":
        headers.setdefault("Idempotency-Key",str(uuid.uuid4()))
    for attempt in range(MAX_ATTEMPT):
        last=attempt==MAX_ATTEMPT-1
        try:
            resp=client.request(method,url,json=json,headers=headers)
        except (httpx.TimeoutException,httpx.TransportError):
            if last:
                raise
            sleep(_backoff(attempt))
            continue
        if resp.status_code not in RETRY_STATUS_CODE or last:
            return resp
        wait=retry_after_seconds(resp)
        sleep(wait if wait is not None else _backoff(attempt))            
        