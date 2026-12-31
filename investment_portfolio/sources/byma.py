import random
import re
import time

from .base import MarketSource, SourceError

BASE = "https://open.bymadata.com.ar/vanoms-be-core/rest/api/bymadata/free/"
LISTS = {"leading-equity": "stock", "general-equity": "stock", "cedears": "cedear"}
SHEET = "bnown/fichatecnica/especies/general"
SHEET_TYPES = {"stock": "Acciones", "cedear": "Cedears"}
# The same instrument with other settlement or in other market segment.
VARIANT = re.compile(r"(\.{0,3}B|\.?[56]|X)$")
MAX_SHEETS = 60
MAX_SHEETS_SECONDS = 40


class BymaSource(MarketSource):
    """Argentine stocks and CEDEARs quoted in pesos.

    BYMA forbids using its content without its authorization: the company
    turns this source on in the settings only if it has it.
    """

    endpoints = frozenset({("POST", BASE + path) for path in (*LISTS, SHEET)})

    def fetch(self, known):
        listed = {}
        for path, kind in LISTS.items():
            for code in self._get_codes(path):
                listed.setdefault((kind, code), None)
        if not listed:
            # Without any quote yet, before the market opens.
            raise SourceError("empty")
        every = known | listed.keys()
        pending = [
            (kind, code) for kind, code in listed
            if (kind, code) not in known and (kind, VARIANT.sub("", code)) not in every - {(kind, code)}
        ]
        # The ones that never can be identified must not block the others.
        random.shuffle(pending)
        rows, unknown = [], []
        limit = time.monotonic() + MAX_SHEETS_SECONDS
        for number, (kind, code) in enumerate(pending):
            if number >= MAX_SHEETS or time.monotonic() > limit:
                unknown.append(code)
                continue
            name = self._get_name(kind, code, every)
            if name:
                rows.append({"kind": kind, "code": code, "name": name, "currency": "ARS"})
            elif name is None:
                unknown.append(code)
        return rows, unknown

    def _get_data(self, path, payload):
        answer = self._request_json("POST", BASE + path, payload)
        data = answer.get("data") if isinstance(answer, dict) else answer
        if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
            raise SourceError("format")
        return data

    def _get_codes(self, path):
        """Codes in pesos with a quote: the lists keep the ones no longer traded."""
        data = self._get_data(path, {
            "excludeZeroPxAndQty": True, "T1": True, "T0": False, "page_size": 2000, "page_number": 1})
        if any("symbol" not in item or "denominationCcy" not in item for item in data):
            raise SourceError("format")
        codes = {self._clean(item["symbol"]).upper() for item in data if item["denominationCcy"] == "ARS"}
        return sorted(code for code in codes if re.fullmatch(r"[A-Z0-9.]{1,12}", code))

    def _get_name(self, kind, code, every):
        """:return: None if it is not known, or an empty text for a variant"""
        sheets = self._get_data(SHEET, {"symbol": code})
        if not sheets or sheets[0].get("tipoEspecie") != SHEET_TYPES[kind]:
            return None
        if kind == "stock":
            return self._clean(sheets[0].get("emisor")) or None
        original = self._clean(sheets[0].get("simboloMercado")).upper()
        if original != code and (kind, original) in every:
            return ""
        return self._clean(sheets[0].get("denominacion")) or None
