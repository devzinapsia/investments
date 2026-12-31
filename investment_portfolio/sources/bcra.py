from datetime import date

from .base import PublicSource, SourceError

URL = "https://api.bcra.gob.ar/estadisticas/v4.0/monetarias/%s"
# Number of each series in the API, and its first date.
SERIES = {"cer": (30, date(2002, 2, 2)), "uva": (31, date(2016, 3, 31))}
PAGE = 3000
MAX_PAGES = 10
# From one day to the next. Beyond, it is other series or a wrong value.
MAX_DAILY_CHANGE = 0.05


class BcraIndexSource(PublicSource):
    """CER and UVA, from the public statistics of the central bank."""

    endpoints = frozenset(("GET", URL % number) for number, _start in SERIES.values())

    def fetch(self, index_type, start):
        """:return: {date: value} from a date to the last one published, which
            is about two weeks ahead"""
        number, first = SERIES[index_type]
        values = {}
        for page in range(MAX_PAGES):
            answer = self._request_json("GET", URL % number, params={
                "desde": max(start, first).isoformat(), "limit": PAGE, "offset": page * PAGE})
            try:
                series = answer["results"][0]
                if series["idVariable"] != number:
                    raise SourceError("format")
                rows = {date.fromisoformat(item["fecha"][:10]): float(item["valor"]) for item in series["detalle"]}
                total = answer["metadata"]["resultset"]["count"]
            except (KeyError, IndexError, TypeError, ValueError) as error:
                raise SourceError("format") from error
            values.update(rows)
            if not rows or len(values) >= total:
                break
        if not values or len(values) < total:
            raise SourceError("format")
        self._check(values)
        return values

    @staticmethod
    def _check(values):
        days = sorted(values)
        if values[days[0]] <= 0:
            raise SourceError("format")
        for before, day in zip(days, days[1:]):
            limit = MAX_DAILY_CHANGE * (day - before).days
            if not abs(values[day] / values[before] - 1) <= limit or values[day] <= 0:
                raise SourceError("format")
