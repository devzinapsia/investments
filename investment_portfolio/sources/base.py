"""Read-only connections to public lists.

Plain classes, not models: nothing here can be called through RPC.
"""

import json
import time

import requests

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 20
MAX_SECONDS = 40
MAX_SIZE = 10 * 1024 * 1024


class SourceError(Exception):
    """The list could not be read. ``reason``: connection, format, missing (not
    published) or empty. It never carries the text of the answer."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class PublicSource:
    """Base of the adapters: one per provider."""

    # The only requests it can make: {(method, url)}. Nobody can configure them.
    endpoints = frozenset()

    def _request(self, method, url, payload=None, params=None):
        if (method, url) not in self.endpoints:
            raise ValueError("Request outside the allowed list")
        limit = time.monotonic() + MAX_SECONDS
        try:
            with requests.request(
                method, url, json=payload, params=params, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
                allow_redirects=False, stream=True,
            ) as response:
                if response.status_code == 404:
                    raise SourceError("missing")
                if response.status_code != 200:
                    raise SourceError("connection")
                content = bytearray()
                for chunk in response.iter_content(64 * 1024):
                    content += chunk
                    if len(content) > MAX_SIZE:
                        raise SourceError("format")
                    if time.monotonic() > limit:
                        raise SourceError("connection")
        except requests.RequestException as error:
            raise SourceError("connection") from error
        return bytes(content)

    def _request_json(self, method, url, payload=None, params=None):
        try:
            return json.loads(self._request(method, url, payload, params))
        except ValueError as error:
            raise SourceError("format") from error

    @staticmethod
    def _clean(value):
        """Text of a cell or of a field, in one line."""
        return " ".join(str(value).split())[:200] if value is not None else ""


class MarketSource(PublicSource):

    def fetch(self, known):
        """Instruments the catalog does not have.

        :param set known: (kind, code) of the ones it already has
        :return: list of dicts: kind, code, name, currency (its code),
            fund_manager and fund_depositary; and the codes left out because
            they could not be identified
        """
        raise NotImplementedError
