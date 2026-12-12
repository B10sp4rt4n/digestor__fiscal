"""SAT-only HTTP verification with every redirect checked before connecting."""
import ipaddress
import socket
import ssl
from urllib.parse import urljoin, urlparse

import requests
import urllib3

from app.core.config import settings


def allowed_url(url):
    try:
        if not isinstance(url, str) or len(url) > 4096 or "\\" in url or any(c.isspace() for c in url):
            return False
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        return (parsed.scheme == "https" and (host == "sat.gob.mx" or host.endswith(".sat.gob.mx"))
                and parsed.port in (None, 443) and not parsed.username and not parsed.password
                and not parsed.fragment)
    except ValueError:
        return False


def public_destination(url):
    addresses = socket.getaddrinfo(urlparse(url).hostname, 443, type=socket.SOCK_STREAM)
    return bool(addresses) and all(ipaddress.ip_address(item[4][0]).is_global for item in addresses)


def fetch_status(url, *, legacy=False):
    pool = None
    try:
        if legacy:
            context = ssl.create_default_context()
            context.set_ciphers("DEFAULT:@SECLEVEL=1")
            pool = urllib3.PoolManager(ssl_context=context)
        for _ in range(4):
            if not allowed_url(url) or not public_destination(url):
                return False
            response = None
            try:
                for method in ("HEAD", "GET"):
                    if pool:
                        response = pool.request(method, url, redirect=False, preload_content=False,
                            retries=False, timeout=urllib3.Timeout(connect=settings.SAT_TIMEOUT, read=settings.SAT_TIMEOUT))
                        code = response.status
                    else:
                        response = requests.request(method, url, timeout=settings.SAT_TIMEOUT,
                                                    allow_redirects=False, stream=True)
                        code = response.status_code
                    if code != 405 or method == "GET":
                        break
                    response.close()
                if code in (301, 302, 303, 307, 308):
                    location = response.headers.get("Location")
                    if not location:
                        return False
                    url = urljoin(url, location)
                    continue
                return 200 <= code < 300
            finally:
                if response is not None:
                    response.close()
        return False
    finally:
        if pool is not None:
            pool.clear()
