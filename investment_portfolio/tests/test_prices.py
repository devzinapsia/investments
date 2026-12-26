import base64
import io
from datetime import timedelta

import openpyxl
from psycopg2 import IntegrityError

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import InvestmentCommon


@tagged("post_install", "-at_install")
class TestPrices(InvestmentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()
        cls.listing = cls.instrument.listing_ids
        cls.Price = cls.env["investment.price"]
        cls.Rate = cls.env["investment.fx.rate"]
        cls.operator = cls.users["operator"]

    def _price(self, price, days=0, listing=None, **vals):
        return self.Price.create({
            "listing_id": (listing or self.listing).id, "date": self.day + timedelta(days=days), "price": price, **vals})

    def _valid(self, days=0, instrument=None, company=None):
        instrument = instrument or self.instrument
        price = self.Price._get_prices(company or self.company_a, instrument, self.day + timedelta(days=days)).get(instrument)
        return price.price if price else None

    def _wizard(self, model, rows, user=None):
        wizard = self.env[model].with_user(user or self.operator).with_context(
            allowed_company_ids=self.company_a.ids).create({})
        wizard.action_download_template()
        book = openpyxl.load_workbook(io.BytesIO(base64.b64decode(wizard.template_file)))
        for row in rows:
            book.worksheets[0].append(row)
        output = io.BytesIO()
        book.save(output)
        wizard.file = base64.b64encode(output.getvalue())
        return wizard

    def _error(self, model, row):
        wizard = self._wizard(model, [row])
        wizard.action_check()
        self.assertEqual(wizard.error_count, 1, row)
        with self.assertRaises(UserError):
            wizard.action_import()
        return wizard.line_ids.error

    # ------------------------------------------------------------------
    # Prices
    # ------------------------------------------------------------------
    def test_listing_of_the_ticker(self):
        self.assertRecordValues(self.listing, [{"code": "SHRD", "currency_id": self.instrument.currency_id.id}])
        instrument = self.env["investment.instrument"].create({"name": "No ticker", "type_id": self.type_test.id})
        self.assertEqual(instrument.listing_ids.code, "NO TICKER")

    def test_e2_06_maximum_age(self):
        self.assertIsNone(self._valid())
        self._price(100)
        self.assertEqual([self._valid(days) for days in (-1, 0, 5, 6)], [None, 100, 100, None])
        self.instrument.price_max_age = 1
        self.assertEqual([self._valid(days) for days in (1, 2)], [100, None])
        self.assertEqual((self.instrument.effective_price_max_age, self.instrument.price_max_age_source), (1, "instrument"))
        self.instrument.price_max_age = 0
        self.company_a.investment_price_max_age = 10
        self.env.invalidate_all()
        self.assertEqual((self.instrument.effective_price_max_age, self.instrument.price_max_age_source), (10, "company"))
        self.assertEqual(self._valid(10), 100)

    def test_last_date_and_source(self):
        self._price(100)
        self._price(110, 1, source="excel")
        self.assertEqual(self._valid(1), 110)
        self._price(120, 1)
        self.assertEqual((self._valid(1), self._valid(0)), (120, 100))

    def test_valuation_listing(self):
        """It never changes to another listing because of a missing price."""
        instrument = self.env["investment.instrument"].create({
            "name": "Bond", "ticker": "BD", "type_id": self.type_test.id, "currency_id": self.foreign.id})
        dollar = instrument.listing_ids
        self.assertEqual(instrument._get_valuation_listing(self.company_a), dollar)
        self._price(5, listing=dollar)
        self.assertEqual(self._valid(instrument=instrument), 5)
        local = dollar.create({
            "instrument_id": instrument.id, "code": "BDL", "currency_id": self.company_a.currency_id.id})
        self.assertEqual(instrument._get_valuation_listing(self.company_a), local)
        self.assertIsNone(self._valid(instrument=instrument))
        instrument.valuation_listing_id = dollar
        self.assertEqual(self._valid(instrument=instrument), 5)
        with self.assertRaises(ValidationError):
            instrument.valuation_listing_id = self.listing

    def test_price_limits(self):
        for price in (0, -1):
            with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"), self.env.cr.savepoint():
                self._price(price)
        self._price(1)
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"), self.env.cr.savepoint():
            self._price(2)
        with self.assertRaises(ValidationError):
            self.Price.create({
                "listing_id": self.listing.id, "price": 1, "date": fields.Date.today() + timedelta(days=2)})

    def test_current_price(self):
        self.Price.create({"listing_id": self.listing.id, "price": 7})
        self.assertEqual(self.instrument.current_price_id.price, 7)
        self.assertFalse(self.env["investment.instrument"].new({"name": "x"}).current_price_id)

    def test_import_prices(self):
        day = self.day
        wizard = self._wizard("investment.price.import", [["shrd", None, day, 100.5], ["SHRD", None, day + timedelta(1), 101]])
        wizard.action_check()
        self.assertEqual((wizard.row_count, wizard.error_count), (2, 0))
        self.assertFalse(self.Price.search_count([]) - self.Price.search_count([("listing_id", "!=", self.listing.id)]))
        wizard.action_import()
        prices = self.Price.search([("listing_id", "=", self.listing.id)], order="date")
        self.assertEqual((prices.mapped("price"), set(prices.mapped("source"))), ([100.5, 101], {"excel"}))
        # The same file again, and one with a correction.
        wizard.action_import()
        self._wizard("investment.price.import", [["SHRD", self.listing.currency_id.name, day, 99]]).action_import()
        self.assertEqual(self.Price.search([("listing_id", "=", self.listing.id)], order="date"), prices)
        self.assertEqual(prices.mapped("price"), [99, 101])

    def test_import_price_errors(self):
        model, day = "investment.price.import", self.day
        self.env["investment.instrument"].create([
            {"name": "Of B", "ticker": "ONLYB", "type_id": self.type_test.id, "company_id": self.company_b.id},
            {"name": "Twin", "ticker": "SHRD", "type_id": self.type_stock.id, "currency_id": self.foreign.id},
        ])
        for row, message in (
            (["NONE", None, day, 1], "does not exist"), (["ONLYB", None, day, 1], "does not exist"),
            (["SHRD", None, day, 1], "several"), (["SHRD", "XXX", day, 1], "does not exist"),
            ([None, None, day, 1], "missing"), (["SHRD", self.foreign.name, None, 1], "date format"),
            (["SHRD", self.foreign.name, "01/02/2024", 1], "date format"),
            (["SHRD", self.foreign.name, fields.Date.today() + timedelta(days=2), 1], "future"),
            (["SHRD", self.foreign.name, day, 0], "greater than zero"), (["SHRD", self.foreign.name, day, None], "number"),
            (["SHRD", self.foreign.name, day, 0.0000001], "too small"), (["SHRD", self.foreign.name, day, "=1+1"], "formula"),
        ):
            with self.subTest(row=row):
                self.assertIn(message, self._error(model, row))
        wizard = self._wizard(model, [["SHRD", self.foreign.name, day, 1]] * 2)
        wizard.action_check()
        self.assertIn("two prices", wizard.line_ids.error)

    # ------------------------------------------------------------------
    # MEP and CCL
    # ------------------------------------------------------------------
    def _rates(self, rate_type, *days):
        found = self.Rate._get_rates(self.company_a, rate_type, [self.day + timedelta(days=item) for item in days])
        return [found.get(self.day + timedelta(days=item)) for item in days]

    def test_rates_by_date(self):
        vals = {"company_id": self.company_a.id, "rate_type": "mep"}
        self.Rate.create([
            {**vals, "date": self.day, "rate": 1000}, {**vals, "date": self.day + timedelta(3), "rate": 1100},
            {**vals, "date": self.day + timedelta(3), "rate": 5, "source": "excel"},
        ])
        self.assertEqual(self._rates("mep", -1, 0, 2, 3, 8, 9), [None, 1000, 1000, 1100, 1100, None])
        # Never replaced by the official one.
        self.assertEqual(self._rates("ccl", 0), [None])
        self.assertEqual(self.Rate._get_rates(self.company_b, "mep", [self.day]), {})

    def test_loaded_prices_keep_their_meaning(self):
        self.listing.currency_id = self.foreign
        self.instrument.price_base = 100
        price = self._price(100)
        for func in (lambda: self.listing.write({"currency_id": self.company_a.currency_id.id}),
                     lambda: self.instrument.write({"price_base": 1})):
            with self.assertRaisesRegex(UserError, "already has prices"):
                func()
        # The same values are not a change.
        self.listing.currency_id = self.foreign
        self.instrument.price_base = 100
        price.unlink()
        self.instrument.price_base = 1

    def test_groups_never_add_prices(self):
        self._price(100)
        self._price(102, source="excel")
        [(average,)] = self.Price._read_group([("listing_id", "=", self.listing.id)], aggregates=["price:avg"])
        self.assertEqual(average, 101)
        for model, names in ((self.Price, ["price"]), (self.Rate, ["rate", "local_price", "dollar_price"])):
            for name in names:
                self.assertEqual(model._fields[name].aggregator, "avg")

    def test_e2_11_uat_12_rates_do_not_reach_accounting(self):
        local, dollar = self.env.ref("base.ARS"), self.Rate._get_dollar()
        (local | dollar).active = True
        company = self.setup_other_company(name="In pesos", currency_id=local.id)["company"]
        self.env["res.currency.rate"].create([
            {"currency_id": currency.id, "company_id": company.id, "name": self.day, "rate": rate}
            for currency, rate in ((local, 1), (dollar, 0.001))])
        before = self.env["res.currency.rate"].search_count([])

        def _bill():
            return self.init_invoice(
                "in_invoice", invoice_date=self.day, amounts=[100], currency=dollar, company=company, post=True)

        self.assertEqual((_bill().amount_untaxed_signed), -100000)
        self.Rate.create([{"company_id": company.id, "rate_type": kind, "date": self.day, "rate": 5000}
                          for kind in ("mep", "ccl")])
        self.assertEqual((_bill().amount_untaxed_signed), -100000)
        self.assertEqual(self.env["res.currency.rate"].search_count([]), before)

    def test_official_rate(self):
        local = self.env.ref("base.ARS")
        local.active = True
        company = self.env["res.company"].create({"name": "In pesos", "currency_id": local.id})
        dollar = self.Rate._get_dollar()
        self.env["res.currency.rate"].create([
            {"currency_id": currency.id, "company_id": company.id, "name": self.day, "rate": rate}
            for currency, rate in ((local, 1), (dollar, 0.001))])
        rates = self.Rate._get_rates(company, "official", [self.day, self.day + timedelta(5), self.day + timedelta(6)])
        self.assertEqual({key: round(rate, 4) for key, rate in rates.items()},
                         {self.day: 1000, self.day + timedelta(5): 1000})

    def test_calculate_with_a_reference_bond(self):
        local_currency = self.env.ref("base.ARS")
        local_currency.active = True
        company = self.env["res.company"].create({"name": "In pesos", "currency_id": local_currency.id})
        self.operator.company_ids |= company
        dollar = self.Rate._get_dollar()
        bond = self.env["investment.instrument"].create({
            "name": "Reference", "type_id": self.type_test.id,
            "listing_ids": [fields.Command.create({"code": code, "currency_id": currency.id}) for code, currency in (
                ("REF", local_currency), ("REFD", dollar), ("REFC", dollar))]})
        listings = {item.code: item for item in bond.listing_ids}
        wizard = self.env["investment.fx.rate.calculate"].with_user(self.operator).with_context(
            allowed_company_ids=company.ids).create({"date": self.day})
        with self.assertRaisesRegex(UserError, "Choose the reference"):
            wizard.action_calculate()
        with self.assertRaises(ValidationError):
            company.investment_local_listing_id = listings["REFD"]
        company.write({
            "investment_local_listing_id": listings["REF"].id, "investment_mep_listing_id": listings["REFD"].id,
            "investment_ccl_listing_id": listings["REFC"].id})
        self._price(90000, listing=listings["REF"])
        self._price(75, listing=listings["REFD"])
        with self.assertRaisesRegex(UserError, "REFC"):
            wizard.action_calculate()
        self._price(72, listing=listings["REFC"])
        for _time in range(2):
            wizard.action_calculate()
        rates = self.Rate.search([("company_id", "=", company.id)], order="rate_type")
        self.assertRecordValues(rates, [
            {"rate_type": "ccl", "rate": 1250, "local_price": 90000, "dollar_price": 72, "source": "calculated"},
            {"rate_type": "mep", "rate": 1200, "local_price": 90000, "dollar_price": 75, "source": "calculated"}])

    def test_import_rates(self):
        model = "investment.fx.rate.import"
        for _time in range(2):
            self._wizard(model, [[self.day, "mep", 1000], [self.day, "CCL", 1050.25]]).action_import()
        rates = self.Rate.search([("company_id", "=", self.company_a.id)], order="rate_type")
        self.assertEqual(rates.mapped("rate"), [1050.25, 1000])
        for row, message in (
            ([self.day, "Blue", 1], "MEP or CCL"), ([None, "MEP", 1], "date format"), ([self.day, "MEP", -1], "greater"),
            ([fields.Date.today() + timedelta(days=2), "MEP", 1], "future"),
        ):
            self.assertIn(message, self._error(model, row))

    # ------------------------------------------------------------------
    # UVA and CER
    # ------------------------------------------------------------------
    def _index(self, value, days=0, index_type="uva", **vals):
        return self.env["investment.index"].create({
            "company_id": self.company_a.id, "index_type": index_type, "date": self.day + timedelta(days=days),
            "value": value, **vals})

    def test_index_only_of_the_exact_date(self):
        Index = self.env["investment.index"]
        self._index(1000)
        self._index(1001, source="excel")
        self._index(500, index_type="cer")
        self.assertEqual(Index._get_value(self.company_a, "uva", self.day), 1000)  # manual first
        self.assertEqual(Index._get_value(self.company_a, "cer", self.day), 500)
        self.assertFalse(Index._get_value(self.company_a, "uva", self.day + timedelta(days=1)))
        self.assertFalse(Index._get_value(self.company_b, "uva", self.day))

    def test_index_published_in_advance(self):
        today = fields.Date.today()
        self._index(1000, date=today + timedelta(days=30))
        with self.assertRaisesRegex(ValidationError, "60 days ahead"), self.env.cr.savepoint():
            self._index(1000, date=today + timedelta(days=62))
        for value in (0, -1):
            with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"), self.env.cr.savepoint():
                self._index(value)

    def test_import_indexes(self):
        model = "investment.index.import"
        future = fields.Date.today() + timedelta(days=20)
        for value in (1050.25, 1050.31):
            self._wizard(model, [[self.day, "uva", value], [self.day, "CER", 480.123456], [future, "UVA", 1100]]).action_import()
        indexes = self.env["investment.index"].search([("company_id", "=", self.company_a.id)], order="date, index_type desc")
        self.assertRecordValues(indexes, [
            {"index_type": "uva", "value": 1050.31, "source": "excel"},
            {"index_type": "cer", "value": 480.123456, "source": "excel"},
            {"index_type": "uva", "value": 1100, "source": "excel"}])
        for row, message in (
            ([self.day, "UVI", 1], "UVA or CER"), ([None, "UVA", 1], "date format"), ([self.day, "UVA", -1], "greater"),
            ([fields.Date.today() + timedelta(days=90), "UVA", 1], "days ahead"),
        ):
            self.assertIn(message, self._error(model, row))
        with self.assertRaisesRegex(UserError, "two values"):
            self._wizard(model, [[self.day, "UVA", 1], [self.day, "uva", 2]]).action_import()

    # ------------------------------------------------------------------
    # Rights
    # ------------------------------------------------------------------
    def test_access(self):
        wizards = ("investment.price.import", "investment.price.import.line", "investment.fx.rate.import",
                   "investment.fx.rate.import.line", "investment.fx.rate.calculate", "investment.index.import",
                   "investment.index.import.line")
        for role, user in [*self.users.items(), ("plain", self.plain_user)]:
            for model in wizards:
                self.assertEqual(self.env[model].with_user(user).has_access("create"), role not in ("reader", "plain"))
        wizard = self._wizard("investment.price.import", [["SHRD", None, self.day, 1]])
        indexes = self._wizard("investment.index.import", [[self.day, "UVA", 1]])
        rates = self.env["investment.fx.rate.calculate"].with_user(self.operator).create({})
        for user in (self.users["reader"], self.plain_user, self.users["admin"]):
            for record, method in ((wizard, "action_import"), (wizard, "action_check"), (indexes, "action_import"), (rates, "action_calculate")):
                with self.assertRaises(AccessError):
                    getattr(record.with_user(user), method)()

    def test_other_company(self):
        instrument = self.env["investment.instrument"].create({
            "name": "Of B", "ticker": "ONLYB", "type_id": self.type_test.id, "company_id": self.company_b.id})
        price = self._price(1, listing=instrument.listing_ids)
        rate = self.Rate.create({"company_id": self.company_b.id, "rate_type": "mep", "date": self.day, "rate": 1})
        index = self._index(1, company_id=self.company_b.id)
        for record in (price, rate, index):
            record = self._as_operator(record)
            for func in (lambda: record.read(["date"]), lambda: record.write({"date": self.day}), record.unlink):
                self.env.invalidate_all()
                with self.assertRaises(AccessError):
                    func()
        with self.assertRaises(AccessError):
            self._as_operator(self.Rate).create({"company_id": self.company_b.id, "rate_type": "ccl", "rate": 1})
        with self.assertRaises(AccessError):
            self._as_operator(self.env["investment.index"]).create({
                "company_id": self.company_b.id, "index_type": "cer", "value": 1})
        with self.assertRaises(AccessError):
            self._as_operator(self.Price).create({"listing_id": instrument.listing_ids.id, "price": 1})
        # Nor move an own one there.
        own = self._as_operator(self._price(1))
        with self.assertRaises((UserError)):
            own.listing_id = instrument.listing_ids.id

    def _as_operator(self, record):
        return record.with_user(self.operator).with_context(allowed_company_ids=self.company_a.ids)
