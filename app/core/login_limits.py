"""Bound failed logins per account and client; no passwords are retained.

Limits are per process. A multi-replica deployment also needs a shared edge limit.
"""
from collections import OrderedDict, deque
import hashlib
import threading
import time

from fastapi import HTTPException
from app.core.config import settings


class LoginLimiter:
    def __init__(self):
        self.failures = OrderedDict()
        self.lock = threading.Lock()

    def _keys(self, username, address):
        digest = hashlib.sha256(username.strip().casefold().encode()).hexdigest()
        return ("account:" + digest, "ip:" + address)

    def _prune(self, key, now):
        values = self.failures.get(key, deque())
        cutoff = now - settings.AUTH_LOGIN_WINDOW_SECONDS
        while values and values[0] <= cutoff:
            values.popleft()
        if not values:
            self.failures.pop(key, None)
        return values

    def check(self, username, address):
        now = time.monotonic()
        with self.lock:
            for key, limit in zip(self._keys(username, address),
                                  (settings.AUTH_LOGIN_FAILURE_LIMIT, settings.AUTH_LOGIN_IP_FAILURE_LIMIT)):
                values = self._prune(key, now)
                if len(values) >= limit:
                    retry = max(1, int(values[0] + settings.AUTH_LOGIN_WINDOW_SECONDS - now) + 1)
                    raise HTTPException(429, "Demasiados intentos. Espera antes de iniciar sesión.",
                                        headers={"Retry-After": str(retry)})

    def failed(self, username, address):
        now = time.monotonic()
        with self.lock:
            for key in self._keys(username, address):
                values = self._prune(key, now)
                values.append(now)
                self.failures[key] = values
                self.failures.move_to_end(key)
            while len(self.failures) > 10000:
                self.failures.popitem(last=False)

    def succeeded(self, username, address):
        with self.lock:
            self.failures.pop(self._keys(username, address)[0], None)


login_limiter = LoginLimiter()
