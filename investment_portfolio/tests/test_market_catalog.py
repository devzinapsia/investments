import csv
from pathlib import Path

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import InvestmentCommon

CATALOG_FILE = Path(__file__).resolve().parent.parent / "data" / "investment.market.catalog.csv"


@tagged("post_install", "-at_install")
class TestMarketCatalog(InvestmentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Catalog = cls.env["investment.market.catalog"]
        cls.Instrument = cls.env["investment.instrument"].with_context(active_test=False)
        (cls.env.ref("base.ARS") | cls.env.ref("base.USD")).active = True
        # Made up rows, so the instruments of the database do not matter.
        cls.stock, cls.cedear, cls.fund, cls.fund_usd = cls.Catalog.sudo().create([
            {"kind": "stock", "code": "ZZTS", "name": "Test stock", "currency_id": cls.env.ref("base.ARS").id},
            {"kind": "cedear", "code": "ZZTC", "name": "Test CEDEAR", "currency_id": cls.env.ref("base.ARS").id},
            {"kind": "fund", "code": "999901", "name": "Test fund - Class A", "currency_id": cls.env.ref("base.ARS").id,
             "fund_manager": "Test manager", "fund_depositary": "Test bank"},
            {"kind": "fund", "code": "999902", "name": "Test fund - Class B", "currency_id": cls.env.ref("base.USD").id,
             "fund_manager": "Test manager", "fund_depositary": "Test bank"},
        ]).with_env(cls.env)
        cls.rows = cls.stock | cls.cedear | cls.fund | cls.fund_usd

    def _load(self, rows):
        return self.Instrument.search(rows.action_load()["domain"])

    def test_data_file(self):
        with CATALOG_FILE.open(encoding="utf-8", newline="") as file:
            rows = list(csv.DictReader(file))
        codes = {(row["kind"], row["code"]): row for row in rows}
        self.assertEqual(len(codes), len(rows))
        self.assertEqual({row["kind"] for row in rows}, {"stock", "cedear", "fund"})
        self.assertEqual({row["currency_id:id"] for row in rows}, {"base.ARS", "base.USD"})
        for row in rows:
            self.assertTrue(row["name"].strip(), row)
            self.assertEqual(bool(row["fund_manager"]), row["kind"] == "fund", row)
        # Codes that are not the ones of the same company abroad.
        for code, name in (("TEN", "Tenaris"), ("TXR", "Ternium"), ("BB", "BlackBerry"), ("HDB", "HDFC"),
                           ("BA.C", "Bank of America"), ("AAPL", "Apple")):
            self.assertIn(name, codes["cedear", code]["name"])
        for code in ("AAPLB", "BA..B", "DWMT1", "TWTR", "GOLD"):
            self.assertNotIn(("cedear", code), codes)
        self.assertTrue(any(row["fund_manager"].startswith("Balanz") for row in rows))

    def test_load(self):
        instruments = self._load(self.rows)
        self.assertEqual(len(instruments), 4)
        by_name = {instrument.name: instrument for instrument in instruments}
        stock, cedear = by_name["Test stock"], by_name["Test CEDEAR"]
        self.assertEqual((stock.ticker, stock.type_id), ("ZZTS", self.env.ref("investment_portfolio.instrument_type_stock")))
        self.assertEqual(cedear.type_id, self.env.ref("investment_portfolio.instrument_type_cedear"))
        # The currency is the one of the market, whatever the one of the company is.
        self.assertEqual((stock | cedear).currency_id, self.env.ref("base.ARS"))
        fund = by_name["Test fund - Class B"]
        self.assertRecordValues(fund, [{
            "ticker": False, "cafci_code": "999902", "fund_manager": "Test manager", "fund_depositary": "Test bank",
            "currency_id": self.env.ref("base.USD").id, "price_base": 1000, "company_id": False,
        }])
        self.assertEqual(fund.listing_ids.currency_id, self.env.ref("base.USD"))

    def test_load_twice(self):
        self._load(self.stock | self.fund)
        self.assertTrue(self.stock.is_loaded and self.fund.is_loaded)
        self.assertFalse(self.cedear.is_loaded)
        self.assertEqual(self.Catalog.search([("id", "in", self.rows.ids), ("is_loaded", "=", True)]),
                         self.stock | self.fund)
        self.assertEqual(self.Catalog.search([("id", "in", self.rows.ids), ("is_loaded", "=", False)]),
                         self.cedear | self.fund_usd)
        self.assertEqual(len(self._load(self.rows)), 2)
        before = self.Instrument.search_count([])
        with self.assertRaisesRegex(UserError, "already loaded"):
            self.rows.action_load()
        self.assertEqual(self.Instrument.search_count([]), before)

    def test_existing_instruments_are_not_changed(self):
        """Archived ones and funds without CAFCI code, loaded by hand, count too."""
        fund_type = self.env.ref("investment_portfolio.instrument_type_fund")
        stock = self.Instrument.create({
            "name": "My own name", "ticker": "zzts", "type_id": self.stock._get_instrument_types()["stock"].id})
        stock.active = False
        fund = self.Instrument.create({"name": "TEST  fund - class a", "type_id": fund_type.id})
        self.assertEqual(self._load(self.rows).mapped("name"), ["Test CEDEAR", "Test fund - Class B"])
        self.assertEqual((stock.name, stock.active), ("My own name", False))
        self.assertFalse(fund.cafci_code or fund.fund_manager)

    def test_ticker_of_another_company(self):
        """It cannot be shared: the new one is only of the active company."""
        self.Instrument.create({
            "name": "Of the other company", "ticker": "ZZTS", "company_id": self.company_b.id,
            "type_id": self.env.ref("investment_portfolio.instrument_type_stock").id})
        accountant = self.users["accountant"]
        rows = (self.stock | self.cedear).with_user(accountant).with_context(allowed_company_ids=self.company_a.ids)
        self.assertFalse(rows[0].is_loaded)
        instruments = self._load(rows)
        self.assertEqual({item.ticker: item.company_id for item in instruments},
                         {"ZZTS": self.company_a, "ZZTC": self.env["res.company"]})

    def test_inactive_currency(self):
        self.patch(self.env.registry["res.currency"], "_check_company_currency_stays_active", lambda currency: None)
        self.env.cr.execute("UPDATE res_currency SET active = FALSE WHERE id = %s", [self.env.ref("base.USD").id])
        self.env.invalidate_all()
        with self.assertRaisesRegex(UserError, "USD"):
            self.rows.action_load()
        self.assertFalse(self.env.ref("base.USD").active)
        self.assertFalse(self.Instrument.search([("ticker", "=", "ZZTS")]))

    def test_access(self):
        for user in [self.plain_user, *(self.users[role] for role in ("reader", "operator"))]:
            with self.assertRaises(AccessError):
                self.stock.with_user(user).action_load()
        for role, user in {**self.users, "plain": self.plain_user}.items():
            rows = self.Catalog.with_user(user)
            for operation in ("create", "write"):
                self.assertEqual(rows.has_access(operation), role in ("accountant", "admin"), (role, operation))
            self.assertEqual(rows.has_access("unlink"), role == "admin", role)
            self.assertEqual(rows.has_access("read"), role != "plain", role)
            if role not in ("accountant", "admin"):
                with self.assertRaises(AccessError):
                    rows.action_search_new()

    def test_edit_archive_and_delete(self):
        """The instruments already loaded stay as they are."""
        self.cr.flush()  # the rows are created in this transaction: close their tracking
        instruments = self._load(self.stock | self.cedear)
        row = self.stock.with_user(self.users["accountant"]).with_context(tracking_disable=False, mail_notrack=False)
        before = len(row.message_ids)
        row.write({"name": "Other name", "code": " zzt9 "})
        self.cr.flush()
        row.invalidate_recordset(["message_ids"])
        self.assertEqual((row.code, row.is_loaded), ("ZZT9", False))
        self.assertGreater(len(row.message_ids), before)
        row.active = False
        self.cedear.with_user(self.users["admin"]).unlink()
        self.assertEqual(set(instruments.mapped("name")), {"Test stock", "Test CEDEAR"})
        self.assertNotIn(row, self.Catalog.search([]))
        # Archived, it is still found by the filter of the loaded ones.
        row.code = "ZZTS"
        self.assertIn(row.with_env(self.env), self.Catalog.with_context(active_test=False).search([("is_loaded", "=", True)]))
        new = self.Catalog.with_user(self.users["accountant"]).create({
            "kind": "stock", "code": "zznew", "name": "New", "currency_id": self.env.ref("base.ARS").id})
        self.assertEqual((new.code, new.source), ("ZZNEW", "manual"))

    def test_code_is_required(self):
        for code in (False, "", "  "):
            with self.assertRaisesRegex(ValidationError, "Enter the code"):
                self.Catalog.sudo().create({
                    "kind": "stock", "code": code, "name": "New", "currency_id": self.env.ref("base.ARS").id})
        with self.assertRaisesRegex(ValidationError, "Enter the code"):
            self.stock.sudo().code = " "

    def test_shipped_rows_are_added_once(self):
        """They never undo what the users have changed."""
        rows = self.Catalog.with_context(active_test=False)
        self.Catalog._load_shipped_rows()
        row = rows.search([("kind", "=", "stock"), ("code", "=", "GGAL")])
        row.write({"name": "My own name", "active": False})
        self.assertFalse(self.Catalog._load_shipped_rows())
        self.assertEqual((row.name, row.active), ("My own name", False))
        self.assertFalse(self.env["ir.model.data"].search_count([
            ("model", "=", "investment.market.catalog"), ("noupdate", "=", False)]))
