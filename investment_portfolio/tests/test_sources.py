import io
import json
from datetime import date, timedelta
from unittest.mock import patch

import openpyxl
import requests

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.service.model import call_kw
from odoo.tests import tagged

from ..sources import SERIES, BcraIndexSource, BymaSource, CafciSource, PublicSource, SourceError
from ..sources import base as sources_base
from ..sources import byma, cafci
from .common import InvestmentCommon

LOGGERS = ("odoo.addons.investment_portfolio.models.investment_market_catalog",
           "odoo.addons.investment_portfolio.models.investment_index")


class Web:
    """Answers of the public lists, by the end of the address."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def __call__(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        answer = next(value for key, value in self.answers.items() if url.endswith(key))
        if callable(answer):
            answer = answer(kwargs)
        if isinstance(answer, Exception):
            raise answer
        response = requests.Response()
        response.status_code = answer if isinstance(answer, int) else 200
        content = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        response.raw = io.BytesIO(content)
        return response


def search_button(model):
    """Like the button of the list, which sends the chosen ids: none."""
    return call_kw(model, "action_search_new", [[]], {})


def web(answers):
    return patch.object(sources_base.requests, "request", Web(answers))


def cafci_file(rows, headers=("Fondo", "Clasificación", "Sociedad Depositaria", "Código CAFCI", "Sociedad Gerente", "Moneda Fondo")):
    book = openpyxl.Workbook()
    sheet = book.active
    for row in ([], ["CAMARA"], headers, [None, "Moneda", "Región"], [], ["Renta Fija"], *rows):
        sheet.append(row)
    content = io.BytesIO()
    book.save(content)
    return content.getvalue()


FUNDS = [
    ["ZZ Fund  - Class A", "ARS", "Bank", 999801, "Manager", "USD"],
    ["ZZ Fund - Class B", "USB", "Bank", 999802, "Manager", "USD"],
    ["ZZ Old (En proceso de liquidacion)", "ARS", "Bank", 999803, "Por Decision CNV", "ARS"],
    ["ZZ Euro", "EUR", "Bank", 999804, "Manager", "EUR"],
]


def quotes(*codes, currency="ARS"):
    return [{"symbol": code, "denominationCcy": currency} for code in codes]


SHEETS = {
    "ZZST": {"tipoEspecie": "Acciones", "emisor": "ZZ STOCK S.A."},
    "ZZRI": {"tipoEspecie": "Derechos", "emisor": "ZZ STOCK S.A."},
    "ZZCE": {"tipoEspecie": "Cedears", "denominacion": "ZZ INC.", "simboloMercado": "ZZCE"},
    "ZZCEQ": {"tipoEspecie": "Cedears", "denominacion": "ZZ INC.", "simboloMercado": "ZZCE"},
}
BYMA = {
    "leading-equity": {"data": quotes("ZZST", "ZZSTB", "ZZRI")},
    "general-equity": {"data": quotes("ZZUSD", currency="USD")},
    "cedears": quotes("ZZCE", "ZZCE.B", "ZZCEQ"),
    byma.SHEET: lambda kwargs: {"data": [SHEETS[kwargs["json"]["symbol"]]]},
}


@tagged("post_install", "-at_install")
class TestSources(InvestmentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Catalog = cls.env["investment.market.catalog"].with_user(cls.users["accountant"])
        # The ones of the other modules are not for these tests.
        cls.company_a.write(dict.fromkeys(cls.Catalog._get_source_fields(), False))
        cls.company_a.investment_fund_source = "cafci"
        cls.company_a.investment_index_source = "bcra"

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------
    def test_only_the_allowed_addresses(self):
        """Attack 7: no other host, address or method can be called."""
        with web({"": 200}) as mocked:
            for source in (CafciSource(), BymaSource(), BcraIndexSource()):
                for method, url in (("GET", "https://example.com/"), ("GET", "http://169.254.169.254/"),
                                    ("DELETE", cafci.URL), ("POST", byma.BASE + "orders")):
                    with self.assertRaises(ValueError):
                        source._request(method, url)
            self.assertFalse(mocked.calls)
        for source in (CafciSource, BymaSource, BcraIndexSource):
            for method, url in source.endpoints:
                self.assertIn(method, ("GET", "POST"))
                self.assertRegex(url, r"^https://(api\.pub\.cafci\.org\.ar|open\.bymadata\.com\.ar|api\.bcra\.gob\.ar)/")

    def test_request_is_safe(self):
        with web({"pb_get": b"content"}) as mocked:
            self.assertEqual(CafciSource()._request("GET", cafci.URL), b"content")
            kwargs = mocked.calls[0][2]
        self.assertFalse(kwargs["allow_redirects"])
        self.assertTrue(kwargs["timeout"])
        self.assertTrue(kwargs.get("verify", True))
        for answer, reason in ((302, "connection"), (500, "connection"), (404, "missing"),
                               (requests.ConnectionError("secret"), "connection"), (requests.Timeout(), "connection"),
                               (b"x" * 200, "format")):
            with self.subTest(answer=answer), web({"pb_get": answer}), patch.object(sources_base, "MAX_SIZE", 100), \
                    self.assertRaises(SourceError) as error:
                CafciSource()._request("GET", cafci.URL)
            self.assertEqual(str(error.exception), reason)
        self.assertFalse(PublicSource.endpoints)

    # ------------------------------------------------------------------
    # Market catalog
    # ------------------------------------------------------------------
    def test_search_funds(self):
        with web({"pb_get": cafci_file(FUNDS)}) as mocked:
            action = search_button(self.Catalog)
            self.assertEqual(len(mocked.calls), 1)
        added = self.Catalog.search(action["params"]["next"]["domain"], order="code")
        self.assertRecordValues(added, [
            {"code": "999801", "name": "ZZ Fund - Class A", "currency_id": self.env.ref("base.ARS").id,
             "fund_manager": "Manager", "fund_depositary": "Bank", "source": "cafci", "kind": "fund"},
            {"code": "999802", "name": "ZZ Fund - Class B", "currency_id": self.env.ref("base.USD").id,
             "fund_manager": "Manager", "fund_depositary": "Bank", "source": "cafci", "kind": "fund"},
        ])
        self.assertIn("999804", action["params"]["message"])
        # Again, with one changed and other archived: nothing is added or undone.
        added[0].name = "My own name"
        added[1].active = False
        with web({"pb_get": cafci_file(FUNDS)}):
            action = search_button(self.Catalog)
        self.assertEqual(action["params"]["next"]["type"], "ir.actions.act_window_close")
        self.assertEqual((added[0].name, added[1].active), ("My own name", False))

    def test_changed_or_broken_file(self):
        before = self.Catalog.with_context(active_test=False).search_count([])
        for content in (b"<html>", cafci_file(FUNDS, headers=("Fondo", "Código CAFCI")), cafci_file([]), 503):
            with self.subTest(content=content), web({"pb_get": content}), self.assertLogs(LOGGERS[0], "WARNING"), \
                    self.assertRaises(UserError):
                search_button(self.Catalog)
        self.assertEqual(self.Catalog.with_context(active_test=False).search_count([]), before)

    def test_byma_only_if_chosen(self):
        with web({"pb_get": cafci_file(FUNDS), **BYMA}) as mocked:
            search_button(self.Catalog)
            self.assertFalse([url for _method, url, _kwargs in mocked.calls if "byma" in url])
        self.company_a.investment_stock_source = "byma"
        with web({"pb_get": cafci_file(FUNDS), **BYMA}):
            action = search_button(self.Catalog)
        added = self.Catalog.search(action["params"]["next"]["domain"], order="code")
        # Neither the variants, nor the rights, nor the ones in dollars.
        self.assertRecordValues(added, [
            {"kind": "cedear", "code": "ZZCE", "name": "ZZ INC.", "source": "byma"},
            {"kind": "stock", "code": "ZZST", "name": "ZZ STOCK S.A.", "source": "byma"}])
        self.assertIn("ZZRI", action["params"]["message"])

    def test_one_source_fails(self):
        """The other one is still used."""
        self.company_a.investment_stock_source = "byma"
        closed = {"leading-equity": {"data": []}, "general-equity": {"data": []}, "cedears": []}
        with web({"pb_get": cafci_file(FUNDS), **closed}), self.assertLogs(LOGGERS[0], "WARNING"):
            action = search_button(self.Catalog)
        self.assertEqual(action["params"]["type"], "warning")
        self.assertEqual(self.Catalog.search_count(action["params"]["next"]["domain"]), 2)

    def test_without_sources(self):
        self.company_a.investment_fund_source = False
        self.company_a.investment_index_source = False
        with web({"": 200}) as mocked:
            for model in ("investment.market.catalog", "investment.index"):
                with self.assertRaises(UserError):
                    search_button(self.env[model].with_user(self.users["accountant"]))
            self.assertFalse(mocked.calls)

    # ------------------------------------------------------------------
    # UVA and CER
    # ------------------------------------------------------------------
    def _bcra(self, values, page=3000):
        """API of the central bank, with its pages, from the last date."""
        def answer(kwargs, number):
            start, offset = date.fromisoformat(kwargs["params"]["desde"]), kwargs["params"]["offset"]
            rows = [{"fecha": day.isoformat(), "valor": value} for day, value in sorted(values.items(), reverse=True)
                    if day >= start]
            return {"metadata": {"resultset": {"count": len(rows)}},
                    "results": [{"idVariable": number, "detalle": rows[offset:offset + page]}]}
        return {f"/{number}": lambda kwargs, number=number: answer(kwargs, number) for number, _first in SERIES.values()}

    def _index_values(self, days=40, value=100.0):
        today = fields.Date.context_today(self.env.user)
        return {today + timedelta(days=14 - number): value - number / 100 for number in range(days)}

    def test_search_indexes(self):
        Index = self.env["investment.index"].with_user(self.users["operator"])
        Index.search([("company_id", "=", self.company_a.id)]).unlink()
        values = self._index_values()
        days = sorted(values)
        by_hand = Index.create({"index_type": "cer", "date": days[-1], "value": 77})
        with web(self._bcra(values)) as mocked:
            action = search_button(Index)
            self.assertEqual(mocked.calls[0][2]["params"]["desde"], "2016-03-31" if "31" in mocked.calls[0][1][-2:] else "2002-02-02")
        self.assertIn("80", action["params"]["message"])
        self.assertEqual(action["params"]["type"], "warning")
        # The one loaded by hand stays, and is the one used.
        self.assertEqual(by_hand.value, 77)
        self.assertEqual(Index._get_value(self.company_a, "cer", days[-1]), 77)
        self.assertEqual(Index._get_value(self.company_a, "uva", days[-1]), 100)
        self.assertEqual(Index._get_value(self.company_b, "uva", days[-1]), 0)
        by_hand.unlink()
        # Twice adds nothing, and a value corrected by the source is corrected.
        count = Index.search_count([])
        values[days[-1]] = 100.01
        with web(self._bcra(values)):
            action = search_button(Index)
        self.assertEqual((Index.search_count([]), action["params"]["type"]), (count, "success"))
        self.assertEqual(Index._get_value(self.company_a, "cer", days[-1]), 100.01)

    def test_index_pages_and_continuation(self):
        """The whole series the first time, and later only the last days."""
        first = SERIES["cer"][1]
        values = {first + timedelta(days=number): 1 + number / 1000 for number in range(25)}
        with web(self._bcra(values, page=10)), patch("odoo.addons.investment_portfolio.sources.bcra.PAGE", 10):
            self.assertEqual(BcraIndexSource().fetch("cer", first), values)
        Index = self.env["investment.index"]
        Index.search([("company_id", "=", self.company_a.id)]).unlink()
        self.assertEqual(Index._get_search_start(self.company_a, "cer"), first)
        today = fields.Date.context_today(Index)
        Index.create([{"index_type": "cer", "date": day, "value": 1, "source": "bcra", "company_id": self.company_a.id}
                      for day in (first, today - timedelta(days=5), today + timedelta(days=10))])
        self.assertEqual(Index._get_search_start(self.company_a, "cer"), today - timedelta(days=30))

    def test_wrong_index_values(self):
        """Other series, a jump or a value that is not a number: nothing is loaded."""
        Index = self.env["investment.index"].with_user(self.users["operator"])
        values = self._index_values()
        jump = {**values, sorted(values)[20]: 300.0}
        zero = {**values, sorted(values)[0]: 0}
        text = {**values, sorted(values)[20]: "x"}
        nan = {**values, sorted(values)[20]: float("nan")}
        other = {key: {"metadata": {"resultset": {"count": 1}}, "results": [
            {"idVariable": 999, "detalle": [{"fecha": "2026-01-01", "valor": 1}]}]} for key in ("/30", "/31")}
        before = Index.search_count([])
        for answers in (self._bcra(jump), self._bcra(zero), self._bcra(text), self._bcra(nan), self._bcra({}), other,
                        {"/30": 500, "/31": 500}, {"/30": [], "/31": []}):
            with web(answers), self.assertLogs(LOGGERS[1], "WARNING"), self.assertRaises(UserError):
                search_button(Index)
        self.assertEqual(Index.search_count([]), before)

    def test_index_cron(self):
        """Only the companies in pesos with a source, and a failure stops nobody."""
        Index = self.env["investment.index"]
        companies = self.env["res.company"].search([])
        companies.investment_index_source = False
        ars = self.env["res.company"].create({"name": "ZZ pesos", "currency_id": self.env.ref("base.ARS").id})
        other = self.env["res.company"].create({"name": "ZZ dollars", "currency_id": self.env.ref("base.USD").id})
        self.assertEqual(ars.investment_index_source, "bcra")
        with web(self._bcra(self._index_values())):
            Index._cron_get_indexes()
            Index._cron_get_indexes()
        self.assertEqual(Index.search_count([("company_id", "=", ars.id)]), 80)
        self.assertFalse(Index.search_count([("company_id", "=", other.id)]))
        with web({"/30": 500, "/31": 500}), self.assertLogs(LOGGERS[1], "WARNING"):
            Index._cron_get_indexes()

    def test_index_access(self):
        for user in (self.plain_user, self.users["reader"]):
            with web({"": 200}) as mocked, self.assertRaises(AccessError):
                search_button(self.env["investment.index"].with_user(user))
            self.assertFalse(mocked.calls)
