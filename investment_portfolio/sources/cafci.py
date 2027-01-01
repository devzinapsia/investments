import re

from .base import MarketSource, SourceError

URL = "https://api.pub.cafci.org.ar/pb_get"
MAX_ROWS = 20000
# Header of each column. The currency is the one of the class of the fund,
# whose header is in the next row.
COLUMNS = {
    "name": "fondo", "code": "código cafci", "fund_manager": "sociedad gerente",
    "fund_depositary": "sociedad depositaria",
}
# USB is the dollar abroad.
CURRENCIES = {"ARS": "ARS", "USD": "USD", "USB": "USD"}
IN_LIQUIDATION = re.compile(r"liquidaci|final de liq", re.IGNORECASE)


class CafciSource(MarketSource):
    """Mutual funds, from the daily sheet of the chamber."""

    endpoints = frozenset({("GET", URL)})

    def fetch(self, known):
        rows, unknown = [], []
        for row in self._read(self._request("GET", URL)):
            if ("fund", row["code"]) in known or IN_LIQUIDATION.search(row["name"]):
                continue
            currency = CURRENCIES.get(row["currency"])
            if row["name"] and currency:
                rows.append({**row, "kind": "fund", "currency": currency})
            else:
                unknown.append(row["code"])
        return rows, unknown

    def _read(self, content):
        with self._open_book(content) as book:
            sheet = book.worksheets[0]
            # The size the file declares may be wrong.
            sheet.reset_dimensions()
            rows = self._parse(sheet.iter_rows(values_only=True))
        if not rows:
            raise SourceError("format")
        return rows

    def _parse(self, sheet):
        columns, rows = {}, []
        for number, cells in enumerate(sheet):
            if number > MAX_ROWS:
                raise SourceError("format")
            cells = [self._clean(cell) for cell in cells]
            if "code" not in columns:
                headers = [cell.lower() for cell in cells]
                if COLUMNS["code"] in headers:
                    if any(header not in headers for header in COLUMNS.values()):
                        raise SourceError("format")
                    columns = {key: headers.index(header) for key, header in COLUMNS.items()}
            elif "currency" not in columns:
                headers = [cell.lower() for cell in cells]
                if "moneda" not in headers:
                    raise SourceError("format")
                columns["currency"] = headers.index("moneda")
            else:
                row = {key: cells[index] if index < len(cells) else "" for key, index in columns.items()}
                # The titles of each group of funds have no code.
                if re.fullmatch(r"[0-9]{1,10}", row["code"]):
                    rows.append(row)
        return rows
