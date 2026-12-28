"""Bounded public assets for explicitly authorized local Obscura render fixtures."""
from __future__ import annotations
import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urljoin, urlsplit

from .browser_site_policy import reachable_publicly

MAX_ASSET = 20 * 1024 * 1024


def fetch_asset(url, depth=0, *, user_agent=None):
    parsed = urlsplit(url)
    if depth > 5 or parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.port not in {None, 443}:
        raise ValueError('Only bounded public HTTPS subresources are permitted')
    addresses = list(dict.fromkeys(info[4][0] for info in socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)))
    if not addresses or any(not reachable_publicly(ipaddress.ip_address(address)) for address in addresses):
        raise ValueError('Private subresource addresses are prohibited')
    # Pin a validated address while preserving TLS and HTTP origin identity. The system lists the kind this network
    # has first; a site with both kinds may still have one that does not answer from here.
    connection = http.client.HTTPSConnection(parsed.hostname, timeout=15)
    for address in addresses:
        try:
            sock = socket.create_connection((address, 443), timeout=max(3, 15 / len(addresses)))
            sock.settimeout(15)
            break
        except OSError:
            if address == addresses[-1]:
                raise
    connection.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=parsed.hostname)
    try:
        connection.request('GET', (parsed.path or '/') + ('?' + parsed.query if parsed.query else ''),
                           headers={'Accept-Encoding': 'identity', **({'User-Agent': user_agent} if user_agent else {})})
        response = connection.getresponse()
        if response.status in {301, 302, 303, 307, 308} and response.getheader('Location'):
            return fetch_asset(urljoin(url, response.getheader('Location')), depth + 1, user_agent=user_agent)
        if int(response.getheader('Content-Length', '0')) > MAX_ASSET:
            raise ValueError('Render subresource exceeds 20 MB')
        data = response.read(MAX_ASSET + 1)
        if len(data) > MAX_ASSET:
            raise ValueError('Render subresource exceeds 20 MB')
        headers = {key: value for key, value in response.getheaders() if key.lower() not in {'transfer-encoding', 'connection', 'content-length', 'set-cookie'}}
        return response.status, headers, data
    finally:
        connection.close()
