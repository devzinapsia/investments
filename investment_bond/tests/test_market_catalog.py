import csv
import io
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import openpyxl

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, freeze_time, tagged

from odoo.addons.investment_portfolio.sources import SourceError
from odoo.addons.investment_portfolio.tests.test_sources import LOGGERS, search_button, web

from ..sources import TreasurySource, treasury
from .common import BondCommon

BONDS_FILE = Path(__file__).resolve().parents[1] / "data" / "investment.market.catalog.bond.csv"
FILE_NAME = "/sites/default/files/estructura_financiera_titulos_publicos_30-11-26.xlsx"
HEADERS = ("Tipo de bono", "Ley aplicable", "Denominación mínima", "Fecha de emisión", "Amortización", "Pago de intereses",
           "Tasa de interés", "Vencimiento Original")
BILL_HEADERS = ("Tipo de Letra", "Ley aplicable", "Fecha de emisión", "Amortización", "Tasa de interés/capitalización", "Vencimiento")


def bond(name, maturity, currency="1 peso", law="Argentina", rate=0.065, issue=datetime(2026, 1, 15)):
    return (name, law, currency, issue, "Integra\nal vencimiento", "Semestral", rate, maturity)


BONDS = [
    ("BONOS EN PESOS",),
    bond("ZZ BOND 1 (*)", datetime(2031, 6, 30)),
    (None, None, " Res. 20"),
    bond("ZZ BOND 2", datetime(2031, 6, 30), currency="1 dólar", rate=0),
    bond("ZZ BOND 3", datetime(2031, 6, 30), currency="1 Eur", law="N.York", rate="Tasa " + "x" * 200),
    bond("ZZ SAME DATES", datetime(2031, 6, 30), rate="TAMAR+5%"),
    bond("ZZ MATURED", datetime(2026, 3, 31)),
    bond("ZZ YENS", datetime(2031, 6, 30), currency="1000 yenes", law="Tokio"),
    bond("ZZ NO CURRENCY", datetime(2031, 6, 30), currency=None),
    bond("ZZ WRONG DATE", "soon"),
    ("(*) A note",),
    *(bond(f"ZZ OTHER {number}", 47000 + number) for number in range(8)),
]
BILLS = [
    ("ZZ/$/30-09-2026", "Argentina", datetime(2026, 1, 15), "Integra", "Cupón cero", datetime(2026, 9, 30)),
    ("ZZ/U$D/30-09-2026", "Argentina", datetime(2026, 1, 15), "Integra", "Cupón cero", datetime(2026, 9, 30)),
]


def bond_file(bonds=BONDS, headers=HEADERS, bills=BILLS, names=("INDICE", "B", "PL", "D", "Z")):
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name in names:
        sheet = book.create_sheet(name)
        rows = [headers, *bonds] if name == "B" else [BILL_HEADERS, *bills] if name == "PL" else [("Other",)]
        for row in [("INDICE",), ("OFICINA",), (), *rows]:
            sheet.append(row)
    content = io.BytesIO()
    book.save(content)
    return content.getvalue()


def answers(content=None, links=(FILE_NAME,)):
    page = "".join('<a href="%s" class="btn">Descargar</a>' % link for link in links)
    return {"titulos-publicos": page.encode(), ".xlsx": content or bond_file()}


@tagged("post_install", "-at_install")
@freeze_time("2026-06-15")
class TestBondCatalog(BondCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Catalog = cls.env["investment.market.catalog"].with_user(cls.users["accountant"]).with_context(
            allowed_company_ids=cls.company_a.ids)
        cls.company_a.write(dict.fromkeys(cls.Catalog._get_source_fields(), False))
        cls.company_a.investment_bond_source = "treasury"
        (cls.env.ref("base.ARS") | cls.env.ref("base.USD")).active = True

    def _search(self, *args, **kwargs):
        with web(answers(*args, **kwargs)):
            action = search_button(self.Catalog)["params"]
        return self.Catalog.search(action["next"].get("domain", [("id", "=", 0)])), action

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------
    def test_search(self):
        added, action = self._search()
        rows = {item.name: item for item in added}
        # The matured one, the yens, the doubtful ones and the titles are not there.
        self.assertEqual(set(rows), {"ZZ BOND 1", "ZZ BOND 2", "ZZ BOND 3", "ZZ SAME DATES", "ZZ/$/30-09-2026",
                                     "ZZ/U$D/30-09-2026", *(f"ZZ OTHER {number}" for number in range(8))})
        self.assertRecordValues(rows["ZZ BOND 1"], [{
            "kind": "sovereign", "code": False, "currency_id": self.env.ref("base.ARS").id, "issue_date": date(2026, 1, 15),
            "maturity_date": date(2031, 6, 30), "law": "ar", "interest_rate": "6,5%", "issuer": "República Argentina",
            "source": "treasury", "payment_terms": "Amortización: Integra al vencimiento\n\nIntereses: Semestral\n\nTasa: 6,5%",
        }])
        self.assertEqual((rows["ZZ BOND 2"].currency_id.name, rows["ZZ BOND 2"].interest_rate), ("USD", "0%"))
        self.assertEqual((rows["ZZ BOND 3"].currency_id.name, rows["ZZ BOND 3"].law, rows["ZZ BOND 3"].interest_rate),
                         ("EUR", "ny", False))
        self.assertIn("x" * 200, rows["ZZ BOND 3"].payment_terms)
        self.assertEqual(rows["ZZ OTHER 0"].maturity_date, date(2028, 9, 4))
        self.assertEqual([rows[name].currency_id.name for name in ("ZZ/$/30-09-2026", "ZZ/U$D/30-09-2026")], ["ARS", "USD"])
        self.assertEqual(rows["ZZ/$/30-09-2026"].kind, "bill")
        # What could not be read is said, a new sheet too.
        for text in ("ZZ NO CURRENCY", "ZZ WRONG DATE", "Z,", "14 "):
            self.assertIn(text, action["message"])
        self.assertEqual(action["type"], "warning")

    def test_search_again(self):
        """Neither the edited ones nor the archived ones come back."""
        added, _action = self._search()
        first, second = added.filtered(lambda item: item.name in ("ZZ BOND 1", "ZZ BOND 2"))
        first.write({"name": "My own name", "code": "zzb1", "maturity_date": date(2032, 1, 1)})
        second.active = False
        again, action = self._search()
        self.assertFalse(again)
        self.assertEqual((first.name, first.code, second.active), ("My own name", "ZZB1", False))
        # Only the new one of the next month.
        new, _action = self._search(bond_file([*BONDS, bond("ZZ NEW", datetime(2033, 1, 31))]),
                                    links=(FILE_NAME, FILE_NAME.replace("30-11-26", "31-12-2026")))
        self.assertEqual(new.mapped("name"), ["ZZ NEW"])

    def test_address(self):
        """Attack 7: only the files of the page, in its host."""
        host = treasury.HOST
        good = host + FILE_NAME
        source = TreasurySource()
        for url in (
            good.replace("www.argentina.gob.ar", "example.com"), good.replace("https", "http"), good + "?x=1",
            good.replace("files/", "files/../"), host + "/sites/default/files/other.xlsx",
            good.replace("argentina.gob.ar", "argentina.gob.ar@example.com"), good.replace(".xlsx", "/x.xlsx"),
        ):
            with self.subTest(url=url), web(answers(links=(url,))) as mocked:
                with self.assertRaises(ValueError):
                    source._request("GET", url)
                with self.assertRaises(SourceError) as error:
                    source.fetch(set())
                # Only the page was read.
                self.assertEqual((error.exception.reason, len(mocked.calls)), ("missing", 1))
        with self.assertRaises(ValueError):
            source._request("POST", good)
        with web(answers(links=(good, FILE_NAME.replace("30-11-26", "31-12-25"), FILE_NAME.replace("files/", "files/2026/12/")))):
            self.assertIn("30-11-26", source._get_file_url())
        with web({"titulos-publicos": answers()["titulos-publicos"], ".xlsx": 302}), self.assertRaises(SourceError):
            source.fetch(set())

    def test_changed_file(self):
        before = self.Catalog.with_context(active_test=False).search_count([])
        for content in (b"<html>", bond_file(headers=("Bono", *HEADERS[1:])), bond_file(headers=("x",) * 8), bond_file(BONDS[:5]),
                        bond_file(names=("INDICE", "PL"))):
            with self.assertLogs(LOGGERS[0], "WARNING"), self.assertRaisesRegex(UserError, "format"):
                self._search(content)
        with patch.object(treasury, "MAX_ROWS", 5), self.assertLogs(LOGGERS[0], "WARNING"), self.assertRaises(UserError):
            self._search()
        self.assertEqual(self.Catalog.with_context(active_test=False).search_count([]), before)

    def test_without_source(self):
        self.assertEqual(self.env["res.company"].create({"name": "New company"}).investment_bond_source, "treasury")
        self.company_a.investment_bond_source = False
        with web({"": 200}) as mocked, self.assertRaises(UserError):
            search_button(self.Catalog)
        self.assertFalse(mocked.calls)

    # ------------------------------------------------------------------
    # Initial list
    # ------------------------------------------------------------------
    def test_data_file(self):
        with BONDS_FILE.open(encoding="utf-8", newline="") as file:
            rows = list(csv.DictReader(file))
        codes = {row["code"]: row for row in rows if row["code"]}
        self.assertEqual(len(codes), sum(bool(row["code"]) for row in rows))
        self.assertEqual(len({row["source_key"] for row in rows}), len(rows))
        for code, maturity, currency, law in (
            ("AL30", "2030-07-09", "USD", "ar"), ("GD30", "2030-07-09", "USD", "ny"), ("TX28", "2028-11-09", "ARS", "ar"),
            ("TZX28", "2028-06-30", "ARS", "ar"), ("TZV28", "2028-06-30", "USD", "ar"), ("TXMD8", "2028-12-15", "ARS", "ar"),
            ("GE38", "2038-01-09", "EUR", "ny"),
        ):
            self.assertEqual((codes[code]["maturity_date"], codes[code]["currency"], codes[code]["law"]),
                             (maturity, currency, law), code)
        for row in rows:
            self.assertTrue(row["name"] and row["kind"] in ("sovereign", "bill"), row)
            self.assertLess(row["issue_date"], row["maturity_date"])

    def test_shipped_bonds_are_added_once(self):
        rows = self.Catalog.sudo().with_context(active_test=False)
        rows.search([("kind", "in", ("sovereign", "bill"))]).unlink()
        loaded = rows._load_shipped_bonds()
        self.assertTrue(loaded.filtered(lambda item: item.code == "AL30"))
        self.assertFalse(rows._load_shipped_bonds())
        with freeze_time("2035-01-01"):
            loaded.unlink()
            self.assertTrue(all(item.maturity_date >= date(2035, 1, 1) for item in rows._load_shipped_bonds()))

    # ------------------------------------------------------------------
    # Load as instruments
    # ------------------------------------------------------------------
    def _create(self, **vals):
        return self.Catalog.create({
            "kind": "sovereign", "code": "ZZ30", "name": "ZZ bond", "currency_id": self.env.ref("base.USD").id,
            "issuer": "ZZ issuer", "issue_date": date(2020, 9, 4), "maturity_date": date(2030, 7, 9), **vals})

    def test_load(self):
        rows = self._create() | self._create(kind="corporate", code="ZZON") | self._create(kind="bill", code="ZZBI")
        instruments = self.env["investment.instrument"].with_user(self.users["accountant"]).search(rows.action_load()["domain"])
        item = instruments.filtered(lambda instrument: instrument.ticker == "ZZ30")
        self.assertRecordValues(item, [{
            "name": "ZZ bond", "type_id": self.type_bond.id, "issuer": "ZZ issuer", "issue_date": date(2020, 9, 4),
            "maturity_date": date(2030, 7, 9), "price_base": 100, "currency_id": self.env.ref("base.USD").id}])
        # The code without a letter is the one quoted in pesos.
        self.assertRecordValues(item.listing_ids, [{"code": "ZZ30", "currency_id": self.env.ref("base.ARS").id}])
        self.assertEqual(set(instruments.type_id.mapped("code")), {"BOND_SOV", "ON", "LETRA"})
        self.assertTrue(all(row.is_loaded for row in rows))
        with self.assertRaisesRegex(UserError, "already loaded"):
            rows.action_load()

    def test_load_without_code(self):
        """Several can have none, and none of them is taken as loaded."""
        self._bond(ticker=False, name="Without ticker")
        rows = self._create(code=False) | self._create(code=" ", name="ZZ other")
        self.assertEqual(rows.mapped("code"), [False, False])
        self.assertFalse(any(row.is_loaded for row in rows))
        self.assertLessEqual(rows, self.Catalog.search([("code", "=", False)]))
        with self.assertRaisesRegex(UserError, "ZZ bond, ZZ other"):
            (rows | self._create()).action_load()

    def test_loaded_with_other_type(self):
        self._bond(ticker="ZZ30")
        self.assertTrue(self._create(kind="bill").is_loaded)
        self.assertFalse(self._create(kind="stock").is_loaded)

    def test_form_and_access(self):
        with Form(self.Catalog) as form:
            form.kind = "provincial"
            form.name = "ZZ province"
            form.currency_id = self.env.ref("base.USD")
            form.maturity_date = date(2031, 1, 1)
        self.assertEqual((form.record.code, form.record.source), (False, "manual"))
        for role in ("reader", "operator"):
            with self.assertRaises(AccessError):
                form.record.with_user(self.users[role]).write({"payment_terms": "x"})
