"""Restrict network requests made with draft provider URLs."""

import http.client
import ipaddress
import socket
import time
import urllib.request
from functools import partial
from urllib.parse import SplitResult, urlsplit

from .openai_compatible import _NoRedirect


class ModelEndpointError(ValueError):
    pass


def endpoint_parts(url: str) -> SplitResult:
    if any(char.isspace() or ord(char) < 32 or char == "\\" for char in url):
        raise ModelEndpointError("Enter a valid model Base URL.")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise ModelEndpointError("Enter a valid model Base URL.") from exc
    if (not parts.hostname or parts.username is not None or parts.query or parts.fragment
            or "?" in url or "#" in url or port == 0):
        raise ModelEndpointError("Enter a model Base URL without credentials, a query, or a fragment.")
    return parts


def _public_address(raw: str) -> bool:
    address = ipaddress.ip_address(raw)
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return _public_address(str(address.ipv4_mapped))
        if address not in ipaddress.ip_network("2000::/3") or address.sixtofour or address.teredo:
            return False
    return address.is_global and not address.is_multicast and not address.is_reserved


class _PublicHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(self._connection, req, context=self._context)

    @staticmethod
    def _connection(host, **kwargs):
        connection = http.client.HTTPSConnection(host, **kwargs)
        addresses = socket.getaddrinfo(connection.host, connection.port, type=socket.SOCK_STREAM)
        if not addresses or not all(_public_address(address[4][0]) for address in addresses):
            raise ModelEndpointError("Use a public HTTPS model endpoint or a supported local model server.")
        # Keep the original hostname for TLS and connect to the checked addresses.
        connection._create_connection = partial(_connect, addresses)
        return connection


def _connect(addresses, _host, timeout, source_address):
    last_error = None
    deadline = time.monotonic() + timeout
    for family, kind, protocol, _, address in addresses:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Timed out connecting to the model endpoint")
        with socket.socket(family, kind, protocol) as candidate:
            try:
                candidate.settimeout(remaining)
                if source_address is not None:
                    candidate.bind(source_address)
                candidate.connect(address)
                return candidate.dup()
            except OSError as exc:
                last_error = exc
    if last_error is not None:
        raise last_error
    raise OSError("Could not connect to the model endpoint")


def open_public_https(request, *, timeout: float):
    if endpoint_parts(request.full_url).scheme != "https":
        raise ModelEndpointError("Remote model endpoints must use HTTPS.")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(), _PublicHTTPSHandler())
    return opener.open(request, timeout=timeout)
