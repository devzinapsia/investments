"""Read-only connections to public lists.

Plain classes, not models: nothing here can be called through RPC.
"""

import io
import json
import time
import zipfile
from contextlib import contextmanager

import requests

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 20
MAX_SECONDS = 40
MAX_SIZE = 10 * 1024 * 1024
MAX_CONTENT_SIZE = 50 * 1024 * 1024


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

    def _is_allowed(self, method, url):
        """Extension point, for the files whose name has a date."""
        return (method, url) in self.endpoints

    def _request(self, method, url, payload=None, params=None):
        if not self._is_allowed(method, url):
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

    @contextmanager
    def _open_book(self, content):
        """Excel file of a list. Any failure reading it is a wrong format."""
        import openpyxl  # noqa: PLC0415, slow and only needed here

        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                if sum(member.file_size for member in archive.infolist()) > MAX_CONTENT_SIZE:
                    raise SourceError("format")
                for name in archive.namelist():
                    text = archive.read(name).replace(b"\0", b"")
                    if b"<!DOCTYPE" in text or b"<!ENTITY" in text:
                        raise SourceError("format")
            book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_links=False)
            try:
                yield book
            finally:
                book.close()
        except SourceError:
            raise
        except Exception as error:  # noqa: BLE001, a damaged file can fail anywhere in the library
            raise SourceError("format") from error

    @staticmethod
    def _clean(value, size=200):
        """Text of a cell or of a field, in one line."""
        return " ".join(str(value).split())[:size] if value is not None else ""


class MarketSource(PublicSource):

    def fetch(self, known):
        """Instruments the catalog does not have.

        :param set known: (kind, code) of the ones it already has
        :return: list of dicts: kind, code, name, currency (its code),
            fund_manager and fund_depositary; and the codes left out because
            they could not be identified. A list without codes gives a
            ``source_key`` that identifies each one
        """
        raise NotImplementedError
