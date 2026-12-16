import httpx
from client import request_with_retries,MAX_ATTEMPT
def make_client(responses):
    calls=[]
    def handler(request):
        calls.append(request)
        item=responses[len(calls)-1]
        if isinstance(item,Exception):
            raise item
        return item
    return httpx.Client(transport=httpx.MockTransport(handler),base_url="http://t"),calls
def no_sleep(_seconds):
    pass

def test_retries_503_then_succeeds():
    client, calls = make_client([httpx.Response(503), httpx.Response(200, json={"ok": 1})])
    resp = request_with_retries(client, "GET", "/x", sleep=no_sleep)
    assert resp.status_code == 200 and len(calls) == 2


def test_does_not_retry_400():
    client, calls = make_client([httpx.Response(400)])
    resp = request_with_retries(client, "GET", "/x", sleep=no_sleep)
    assert resp.status_code == 400 and len(calls) == 1
def test_post_reuses_idempotency_key():
    client, calls = make_client([httpx.Response(503), httpx.Response(200)])
    request_with_retries(client, "POST", "/x", json={}, sleep=no_sleep)
    keys = [c.headers["Idempotency-Key"] for c in calls]
    assert len(keys) == 2 and keys[0] == keys[1]


def test_gives_up_after_max_attempts():
    client, calls = make_client([httpx.Response(503) for _ in range(MAX_ATTEMPT)])
    resp = request_with_retries(client, "GET", "/x", sleep=no_sleep)
    assert resp.status_code == 503 and len(calls) == MAX_ATTEMPT

