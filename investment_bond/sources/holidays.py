import html
import re
from datetime import date

from odoo.addons.investment_portfolio.sources import PublicSource, SourceError

YEARS = range(2016, 2100)
MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
# A list with less is not the one of a whole year.
MIN_HOLIDAYS = 8


class HolidaySource(PublicSource):
    url = None

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        cls.endpoints = frozenset(("GET", cls.url % year) for year in YEARS)

    def fetch(self, year):
        """:return: {date: name} of the days without banks of one year"""
        if year not in YEARS:
            raise SourceError("missing")
        # Only of that year: the list may have the first day of the next one,
        # and one holiday is enough to take a year as loaded.
        holidays = {day: name for day, name in self._read(self.url % year) if day.year == year and name}
        if len(holidays) < MIN_HOLIDAYS:
            raise SourceError("format")
        return holidays

    def _read(self, url):
        """:return: list of (date, name)"""
        raise NotImplementedError


class InteriorSource(HolidaySource):
    """National holidays, from the file of the official calendar."""

    url = "https://www.argentina.gob.ar/sites/default/files/holidays-%s-es.json"
    kinds = ("inamovible", "trasladable", "turistico")

    def _read(self, url):
        answer = self._request_json("GET", url)
        try:
            events = [element["item"] for element in answer["mainEntity"]["itemListElement"]]
            # The non-working days are only for the people of some religions,
            # but on Holy Thursday the banks are closed. The special ones are
            # holidays of some provinces.
            return [
                (date.fromisoformat(event["startDate"]), self._clean(event["name"])) for event in events
                if event["additionalProperty"]["value"] in self.kinds or "jueves santo" in event["name"].lower()]
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise SourceError("format") from error


class BcraSource(HolidaySource):
    """Bank holidays, from the page of the central bank."""

    url = "https://www.bcra.gob.ar/consulta-feriados-bancarios-%s/"
    row = re.compile(r"<td[^>]*>\s*(\d{1,2}) ([a-z]{3})[a-z]*\.? (\d{4})\s*</td>\s*<td[^>]*>([^<]*)</td>", re.IGNORECASE)

    def _read(self, url):
        text = self._request("GET", url).decode("utf-8", "replace")
        try:
            return [
                (date(int(year), MONTHS.index(month.lower()) + 1, int(day)), self._clean(html.unescape(name)))
                for day, month, year, name in self.row.findall(text)]
        except ValueError as error:
            raise SourceError("format") from error
