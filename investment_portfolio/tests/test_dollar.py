from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged

from .common import InvestmentCommon


@tagged("post_install", "-at_install")
class TestDollar(InvestmentCommon):
    """MEP and CCL by instrument, only for the types that allow them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()
        # The foreign currency of the tests acts as the dollar.
        cls.startClassPatcher(patch.object(
            type(cls.env["investment.fx.rate"]), "_get_dollar", lambda self: cls.foreign.with_env(self.env)))
        cls.instrument.type_id.allows_dollar = True
        cls.gap_account = cls.env["account.account"].create({
            "name": "Gap", "code": "TGAP1", "account_type": "income_other"})
        cls.profile_a.dollar_gap_account_id = cls.gap_account
        cls.env["investment.instrument.listing"].create({
            "instrument_id": cls.instrument.id, "code": "TSTD", "currency_id": cls.foreign.id})
        cls.instrument.valuation_listing_id = cls.instrument.listing_ids.filtered(
            lambda item: item.currency_id == cls.foreign)[:1]

    def _rate(self, rate, days=0, rate_type="mep"):
        return self.env["investment.fx.rate"].create({
            "company_id": self.company_a.id, "rate_type": rate_type, "rate": rate, "date": self.day + timedelta(days=days)})

    def _value(self, days, confirm=True):
        valuation = self.env["investment.valuation"].create({"date": self.day + timedelta(days=days)})
        valuation.action_calculate()
        if confirm:
            valuation.action_confirm()
            self._assert_books()
        return valuation

    def _official(self, rate, days):
        self.env["res.currency.rate"].create({
            "currency_id": self.foreign.id, "company_id": self.company_a.id, "name": self.day + timedelta(days=days),
            "rate": 1 / rate})

    def test_e3_01_uat_11_initial_gap(self):
        self.instrument.dollar = "mep"
        self._rate(1200)
        self._operation("buy", 10, 100, **self._foreign(1000))
        self._set_price(100)
        valuation = self._value(0)
        self.assertRecordValues(valuation, [{
            "price_result": 0, "fx_result": 0, "dollar_gap_result": 200000, "result": 200000}])
        balance = {line.account_id: line.balance for line in valuation.move_ids.line_ids}
        self.assertEqual(balance[self.gap_account], -200000)
        # Only once: afterwards, only the change of the MEP.
        self._rate(1300, 1)
        self._set_price(110, 1)
        valuation = self._value(1)
        self.assertRecordValues(valuation, [{
            "price_result": 130000, "fx_result": 100000, "dollar_gap_result": 0}])
        valuation.action_reverse()
        self._assert_books()

    def test_gap_of_a_sale(self):
        """Each purchase books its gap once, with a sale or a valuation."""
        for method in ("average", "fifo"):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.instrument.write({"dollar": "mep", "cost_method": method})
                self._rate(1200)
                self._operation("buy", 10, 100, **self._foreign(1000))
                sale = self._operation("sell", 4, 110, days=1, **self._foreign(1250))
                self.assertRecordValues(sale, [{
                    "dollar": "mep", "dollar_gap_result": 80000, "fx_result": 20000, "sale_result": 50000}])
                balance = {line.account_id: line.balance for line in sale.result_move_id.line_ids}
                self.assertEqual(balance[self.gap_account], -80000)
                self._assert_books()
                self._operation("transfer", 3, days=1, dest_account_id=self.bank_account.id)
                self._rate(1250, 2)
                self._set_price(100, 2)
                self.assertRecordValues(self._value(2), [{
                    "price_result": 0, "fx_result": 30000, "dollar_gap_result": 120000}])
                later = self._operation("sell", 3, 100, days=3, **self._foreign(1250))
                self.assertRecordValues(later, [{"dollar_gap_result": 0, "fx_result": 0, "sale_result": 0}])
                self._assert_books()
                savepoint.rollback()

    def test_e3_02_no_rate(self):
        """The official dollar never replaces the one of the instrument."""
        self.instrument.dollar = "ccl"
        self._official(1000, 0)
        self._rate(1200)
        draft = self._operation("buy", 10, 100, confirm=False, currency_id=self.foreign.id)
        self.assertFalse(draft.rate)
        draft.rate = 1000
        with self.assertRaisesRegex(UserError, "There is no CCL"), self.env.cr.savepoint():
            draft.action_confirm()
        self._rate(1300, rate_type="ccl")
        draft.invalidate_recordset()
        proposed = self._operation("buy", 10, 100, confirm=False, currency_id=self.foreign.id)
        self.assertRecordValues(proposed, [{"rate": 1300, "rate_date": self.day, "dollar": "ccl"}])
        operator = proposed.with_user(self.users["operator"])
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            operator.write({"dollar": "official"})
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            operator.copy({"dollar": "official"})
        proposed.action_confirm()
        self._set_price(100, 9)
        valuation = self._value(9, confirm=False)
        self.assertEqual(valuation.line_ids.issue, "rate")

    def test_e3_15_only_the_types_that_allow_it(self):
        self.instrument.type_id.allows_dollar = False
        for record in (self.instrument, self.instrument.type_id):
            with self.assertRaisesRegex(ValidationError, "official rate"), self.env.cr.savepoint():
                record.dollar = "mep"
        self._official(1000, 0)
        self._rate(1200)
        operation = self._operation("buy", 10, 100, currency_id=self.foreign.id)
        self.assertRecordValues(operation, [{"dollar": "official", "rate": 1000}])
        self.assertEqual(self._pool(self.broker_account).dollar, "official")
        self.assertTrue(self.env.ref("investment_portfolio.instrument_type_cedear").allows_dollar)
        for name in ("stock", "fund"):
            self.assertFalse(self.env.ref("investment_portfolio.instrument_type_%s" % name).allows_dollar)
        with self.assertRaisesRegex(UserError, "official rate"), self.env.cr.savepoint():
            self._change("mep", 1)

    def test_inherited_and_fixed(self):
        self.instrument.type_id.dollar = "ccl"
        self.assertRecordValues(self.instrument, [{"effective_dollar": "ccl", "dollar_source": "type"}])
        self._operation("buy", 10, 100)
        self.instrument.dollar = "mep"
        self.assertRecordValues(self.instrument, [{"effective_dollar": "ccl", "dollar_source": "operations"}])

    def test_draft_older_than_the_dollar(self):
        """The dollar is the one of the confirmation; the rate, the reviewed one."""
        self._rate(1200)
        draft = self._operation("buy", 10, 100, confirm=False, **self._foreign(1000))
        self.assertEqual(draft.dollar, "official")
        self.instrument.dollar = "mep"
        draft.action_confirm()
        self.assertRecordValues(draft, [{"dollar": "mep", "rate": 1000, "gross_company_amount": 1000000}])
        self.assertEqual(draft.lot_ids.dollar_gap, 200)

    def _change(self, dollar, days):
        action = self.env["investment.cost.change"].with_user(self.users["admin"]).create({
            "instrument_ids": self.instrument.ids, "dollar": dollar, "reason": "New policy",
            "date": self.day + timedelta(days=days)}).action_change()
        self._assert_books()
        return self.env["investment.operation"].search(action["domain"])

    def test_change_of_dollar(self):
        """The jump between dollars goes to its account, and the past stays."""
        for method in ("average", "fifo"):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.instrument.cost_method = method
                self._official(1000, 0)
                self._operation("buy", 10, 100, **self._foreign(1000))
                self._set_price(110)
                self.assertEqual(self._value(0).price_result, 100000)
                with self.assertRaisesRegex(UserError, "Both dollars"), self.env.cr.savepoint():
                    self._change("mep", 1)
                self._rate(1200, 1)
                change = self._change("mep", 1)
                self.assertRecordValues(change, [{"old_dollar": "official", "new_dollar": "mep", "new_cost_method": method}])
                self.assertEqual(self.instrument._get_dollar_type(self.company_a, self.day), "official")
                self.assertEqual(self.instrument._get_dollar_type(self.company_a), "mep")
                self._rate(1250, 2)
                self.assertRecordValues(self._value(2), [{
                    "price_result": 0, "fx_result": 55000, "dollar_gap_result": 220000}])
                savepoint.rollback()

    def test_cancel_change_of_dollar(self):
        self._official(1000, 0)
        self._operation("buy", 10, 100, **self._foreign(1000))
        self._rate(1200, 1)
        change = self._change("mep", 1)
        change.with_user(self.users["admin"]).action_cancel()
        self.assertEqual(self.instrument._get_dollar_type(self.company_a), "official")
        self._assert_books()

    def test_position_uses_the_dollar_of_the_instrument(self):
        self.instrument.dollar = "mep"
        self._official(1000, 0)
        self._rate(1200)
        self._operation("buy", 10, 100, **self._foreign(1200))
        self._set_price(110)
        self.env.flush_all()
        self.env.invalidate_all()
        line = self.env["investment.position.report"].with_context(
            investment_position_date=fields.Date.to_string(self.day)).search([("company_id", "=", self.company_a.id)])
        self.assertEqual(line.market_value, 1320000)

    def test_argentine_and_foreign_stocks(self):
        local = self.env.ref("investment_portfolio.instrument_type_stock")
        foreign = self.env.ref("investment_portfolio.instrument_type_stock_foreign")
        dollar = self.env.ref("base.USD")
        dollar.active = True
        self.assertEqual((local.allows_dollar, foreign.allows_dollar), (False, True))
        company = self.env["res.company"].create({"name": "New company"})
        self.assertEqual(foreign.with_company(company).dollar, "ccl")
        foreign.with_company(company).dollar = "mep"
        foreign._set_foreign_stock_dollar()
        self.assertEqual(foreign.with_company(company).dollar, "mep")
        foreign._set_foreign_stock_dollar(self.company_a)
        Instrument = self.env["investment.instrument"]
        stock = Instrument.create({"name": "Foreign", "ticker": "FRGN", "type_id": foreign.id})
        self.assertEqual((stock.currency_id, stock.listing_ids.currency_id, stock.effective_dollar), (dollar, dollar, "ccl"))
        stock = Instrument.create({"name": "Local", "ticker": "LOCL", "type_id": local.id})
        self.assertEqual((stock.currency_id, stock.effective_dollar), (self.company_a.currency_id, "official"))
        with Form(Instrument) as form:
            form.name = "By form"
            form.type_id = foreign
            self.assertEqual(form.currency_id, dollar)
            form.type_id = local
            self.assertEqual(form.currency_id, self.company_a.currency_id)

    def test_types_show_the_inherited_parameters(self):
        self.company_a.write({"investment_cost_method": "fifo", "investment_profile_id": self.profile_a.id})
        self.type_test.cost_scope = "company"
        self.assertRecordValues(self.type_test, [{
            "cost_method": False, "effective_cost_method": "fifo", "effective_cost_scope": "company",
            "effective_profile_id": self.profile_a.id}])
