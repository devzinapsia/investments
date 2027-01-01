import html
import re
from datetime import date, datetime

from odoo.addons.investment_portfolio.sources import MarketSource, SourceError

HOST = "https://www.argentina.gob.ar"
PAGE = HOST + "/economia/finanzas/estructura-financiera-de-titulos-publicos"
# The name of the file has the date of its data, and sometimes a number.
FILE = re.compile(
    re.escape(HOST) + r"/sites/default/files/(?:\d{4}/\d{2}/)?"
    r"estructura_financiera_titulos_publicos_(\d{2})-(\d{2})-(\d{2}|\d{4})(?:_\d{1,2})?\.xlsx", re.ASCII)
LINK = re.compile(r'href="([^"]{1,300})"')
SHEETS = {**dict.fromkeys(("A.1", "A.2", "A.3", "A.5", "A.6", "B", "C"), "sovereign"), "PL": "bill"}
# Index, GDP units, non-transferable bills, guaranteed loans and the bills
# placed directly with public entities.
IGNORED_SHEETS = {"INDICE", "A.4", "A.7", "D", "E", "OL"}
# Start of the header of each column: the rest changes from one sheet to other.
COLUMNS = {
    "name": "tipo de", "law": "ley aplicable", "issue_date": "fecha de emisión", "amortization": "amortización",
    "rate": "tasa de interés", "maturity_date": "vencimiento",
}
OPTIONAL_COLUMNS = {"denomination": "denominación", "interest": "pago de intereses"}
CURRENCIES = (("ARS", re.compile(r"\bpesos?\b")), ("USD", re.compile(r"\bd[óo]lar")), ("EUR", re.compile(r"\beur(?:os?)?\b")))
NAME_CURRENCIES = (("USD", re.compile(r"/U\$[SD]/")), ("ARS", re.compile(r"/\$/")))
LAWS = (("ar", "argentina"), ("ny", "york"))
IGNORED_LAWS = ("londres", "tokio")
ISSUER = "República Argentina"
MAX_ROWS = 2000
MAX_TERMS = 3000
# With less, it is not the whole list.
MIN_BONDS = 10


class TreasurySource(MarketSource):
    """National bonds and bills, from the monthly file of their issuer.

    It has no codes: each one is identified by its sheet, dates, currency and
    law. The texts about its payments are only to read.
    """

    endpoints = frozenset({("GET", PAGE)})

    def _is_allowed(self, method, url):
        return super()._is_allowed(method, url) or method == "GET" and bool(FILE.fullmatch(url))

    def fetch(self, known):
        rows, unknown = [], []
        with self._open_book(self._request("GET", self._get_file_url())) as book:
            if "B" not in book.sheetnames:
                raise SourceError("format")
            for sheet in book.worksheets:
                title = sheet.title.strip()
                if title in SHEETS:
                    sheet.reset_dimensions()
                    self._parse(title, sheet.iter_rows(values_only=True), rows, unknown)
                elif title not in IGNORED_SHEETS:
                    unknown.append(self._clean(title, 40))
        if len(rows) < MIN_BONDS:
            raise SourceError("format")
        return rows, unknown

    def _get_file_url(self):
        """The newest file of the page."""
        page = self._request("GET", PAGE).decode("utf-8", "replace")
        files = []
        for link in LINK.findall(page):
            url = html.unescape(link)
            match = FILE.fullmatch(HOST + url if url.startswith("/") else url)
            if match:
                day, month, year = match.groups()
                files.append((year[-2:], month, day, match.group()))
        if not files:
            raise SourceError("missing")
        return max(files)[-1]

    def _parse(self, title, cells, rows, unknown):
        columns, keys = {}, {row["source_key"] for row in rows}
        for number, values in enumerate(cells):
            if number > MAX_ROWS:
                raise SourceError("format")
            if not columns:
                columns = self._get_columns([self._clean(value).lower() for value in values])
                continue
            row = {key: values[index] if index < len(values) else None for key, index in columns.items()}
            name = self._clean(row["name"]).removesuffix("(*)").strip()
            # Titles, notes and the second line of the rules have no dates.
            if not name or row["issue_date"] is None and row["maturity_date"] is None:
                continue
            law_text = self._clean(row["law"]).lower()
            if any(text in law_text for text in IGNORED_LAWS):
                continue
            issue_date, maturity_date = self._get_date(row["issue_date"]), self._get_date(row["maturity_date"])
            currency = self._get_currency(name, self._clean(row.get("denomination")).lower())
            law = next((key for key, text in LAWS if text in law_text), None)
            if not (issue_date and maturity_date and issue_date < maturity_date and currency and law):
                unknown.append(name)
                continue
            key = base_key = "|".join(("treasury", title, str(issue_date), str(maturity_date), currency, law))
            # Two with the same dates: with fixed and with variable rate.
            repeated = 1
            while key in keys:
                repeated += 1
                key = f"{base_key}|{repeated}"
            keys.add(key)
            rate = self._get_rate(row["rate"])
            rows.append({
                "kind": SHEETS[title], "name": name, "currency": currency, "source_key": key, "issuer": ISSUER,
                "issue_date": issue_date, "maturity_date": maturity_date, "law": law,
                # The long ones are complete in the terms.
                "interest_rate": rate if len(rate) <= 80 else "",
                "payment_terms": "\n\n".join(
                    f"{label}: {text}" for label, text in (
                        ("Amortización", self._clean(row["amortization"], MAX_TERMS)),
                        ("Intereses", self._clean(row.get("interest"), MAX_TERMS)), ("Tasa", rate)) if text),
            })
        if not columns:
            raise SourceError("format")

    @staticmethod
    def _get_columns(headers):
        if not any(header.startswith(COLUMNS["law"]) for header in headers):
            return {}
        columns = {
            key: next((index for index, header in enumerate(headers) if header.startswith(text)), None)
            for key, text in {**COLUMNS, **OPTIONAL_COLUMNS}.items()}
        if any(columns[key] is None for key in COLUMNS):
            raise SourceError("format")
        return {key: index for key, index in columns.items() if index is not None}

    @staticmethod
    def _get_date(value):
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        if isinstance(value, (int, float)) and 30000 < value < 80000:
            # Without the format of a date: days from the start of Excel.
            return date.fromordinal(date(1899, 12, 30).toordinal() + int(value))
        match = re.fullmatch(r"\s*(\d{1,2})[/-](\d{1,2})[/-](\d{4})\s*", str(value))
        try:
            return date(int(match[3]), int(match[2]), int(match[1])) if match else None
        except ValueError:
            return None

    @staticmethod
    def _get_currency(name, denomination):
        """The one of its nominals. Never a default one."""
        for text, currencies in ((denomination, CURRENCIES), (name, NAME_CURRENCIES)):
            for currency, pattern in currencies:
                if pattern.search(text):
                    return currency
        return None

    def _get_rate(self, value):
        if isinstance(value, (int, float)):
            return f"{value * 100:.4f}".rstrip("0").rstrip(".").replace(".", ",") + "%"
        return self._clean(value, MAX_TERMS)
