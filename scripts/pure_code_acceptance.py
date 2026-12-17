"""Local transport for the cross-repository acceptance test. No socket or production credentials."""
import base64
import json
import sys
import threading
from unittest.mock import patch
import pure_code_worker as worker


def run():
    root = worker.PURE_CODE_DIR / 'output' / 'acceptance'
    lock = threading.Lock()

    def request(base, token, method, path, *, raw_body=None, json_body=None, headers=None, **_):
        with lock:
            print(json.dumps(dict(method=method, path=path, body=json_body, headers=headers,
                                  chunk=base64.b64encode(raw_body).decode() if raw_body else None)), flush=True)
            reply = json.loads(sys.stdin.readline())
            if reply['status'] >= 400:
                raise worker.HttpErrorStatus(reply['status'], reply['body'].get('error', 'unknown'))
            return reply['body']

    with patch.object(worker, '_api_request', request):
        if not worker.process_once('offline', 'offline', jobs_dir=root, chunk_size=262144):
            raise RuntimeError('No claim')


if __name__ == '__main__':
    run()
