from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import InvestmentCommon


@tagged("post_install", "-at_install")
class TestWaiting(InvestmentCommon):
    """Operations that wait for the close, and the result in dollars."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()
        # The foreign currency of the tests acts as the dollar.
        cls.startClassPatcher(patch.object(
            type(cls.env["investment.fx.rate"]), "_get_dollar", lambda self: cls.foreign.with_env(self.env)))
        cls.instrument.type_id.allows_dollar = True

    def _rate(self, rate, days=0, rate_type="ccl"):
        return self.env["investment.fx.rate"].create({
            "company_id": self.company_a.id, "rate_type": rate_type, "rate": rate, "date": self.day + timedelta(days=days)})

    def _official(self, rate, days=0):
        return self.env["res.currency.rate"].create({
            "currency_id": self.foreign.id, "company_id": self.company_a.id, "name": self.day + timedelta(days=days),
            "rate": 1 / rate})

    def _wait(self, operation_type, quantity, price=0.0, days=0, **vals):
        operation = self._operation(operation_type, quantity, price, days, confirm=False, **vals)
        operation.action_wait()
        return operation

    def _listing(self, currency, code):
        return self.env["investment.instrument.listing"].create({
            "instrument_id": self.instrument.id, "code": code, "currency_id": currency.id})

    def _entry(self, operation):
        return sorted(
            (line.move_id.investment_role, line.account_id.code, line.balance, line.amount_currency)
            for line in operation.move_ids.line_ids)

    def test_e3_03_reserved_quantity(self):
        self._operation("buy", 100, 10)
        waiting = self._wait("sell", 80)
        self.assertEqual(waiting.state, "waiting")
        self.assertFalse(waiting.ledger_ids or waiting.move_ids or waiting.name)
        self.assertEqual(self._pool(self.broker_account).quantity, 100)
        second = self._operation("sell", 30, 12, confirm=False)
        self.assertEqual(second.available_quantity, 20)
        with self.assertRaisesRegex(UserError, "reserved by sales"), self.env.cr.savepoint():
            second.action_confirm()
        with self.assertRaisesRegex(UserError, "reserved by sales"), self.env.cr.savepoint():
            self._wait("sell", 30)
        with self.assertRaisesRegex(UserError, "reserved by sales"), self.env.cr.savepoint():
            self._operation("transfer", 30, dest_account_id=self.bank_account.id)
        # Its own reservation does not count, and going back frees it.
        self.assertEqual(waiting.available_quantity, 100)
        waiting.action_stop_waiting()
        self.assertEqual(waiting.state, "draft")
        second.action_confirm()
        self._assert_books()

    def test_e3_04_same_as_a_direct_sale(self):
        self.instrument.dollar = "ccl"
        listing = self._listing(self.foreign, "TSTD")
        self._rate(1200)
        self._operation("buy", 100, 10, **self._foreign(1200))
        self._rate(1250, 1)
        direct = self._operation("sell", 80, 12, days=2, confirm=False, listing_id=listing.id, **self._foreign(1300))
        with self.env.cr.savepoint() as savepoint:
            direct.action_confirm()
            expected = self._entry(direct), direct.sale_result, direct.fx_result, direct.cost_amount
            savepoint.rollback()
        self.env.invalidate_all()
        waiting = self._operation(
            "sell", 80, days=2, confirm=False, listing_id=listing.id, currency_id=self.foreign.id)
        self.assertEqual(waiting.rate, 1250)  # proposed, of the day before
        waiting.action_wait()
        # The rate of the day before is not the one of the close.
        self.assertRecordValues(waiting, [{"rate": 0, "price": 0, "is_price_pending": True, "is_rate_pending": True}])
        with self.assertRaisesRegex(UserError, "no exchange rate"), self.env.cr.savepoint():
            waiting.action_confirm()
        rate = self._rate(1290, 2)
        self.assertEqual(waiting.rate, 1290)
        rate.rate = 1300  # corrected
        self.assertEqual(waiting.rate, 1300)
        self.env["investment.price"].create({"listing_id": listing.id, "date": self.day + timedelta(days=1), "price": 9})
        self.assertFalse(waiting.price)
        self.env["investment.price"].create({"listing_id": listing.id, "date": self.day + timedelta(days=2), "price": 12})
        self.assertRecordValues(waiting, [{"price": 12, "state": "waiting", "gross_company_amount": 1248000}])
        waiting.action_confirm()
        self.assertEqual(
            (self._entry(waiting), waiting.sale_result, waiting.fx_result, waiting.cost_amount), expected)
        self.assertRecordValues(waiting, [{"state": "confirmed", "is_price_pending": False, "is_rate_pending": False}])
        self._assert_books()

    def test_e3_05_peso_sale_in_dollars(self):
        self.instrument.dollar = "ccl"
        self._rate(1000)
        self._operation("buy", 100, 600)
        self._rate(1100, 1)
        sale = self._operation("sell", 100, 1200, days=2)
        # Never with the rate of the day before.
        self.assertRecordValues(sale, [{"state": "confirmed", "has_dollar_amount": False, "has_dollar_result": False}])
        self._rate(1200, 2)
        sale.invalidate_recordset()
        self.assertRecordValues(sale, [{
            "result_dollar": "ccl", "dollar_rate": 1200, "dollar_amount": 100, "dollar_cost": 60, "dollar_result": 40}])

    def test_dollar_result_without_the_rate_of_the_purchase(self):
        self.instrument.dollar = "ccl"
        self._operation("buy", 100, 600)
        self._rate(1200, 9)
        sale = self._operation("sell", 50, 1200, days=9)
        self.assertRecordValues(sale, [{"has_dollar_amount": True, "dollar_amount": 50, "has_dollar_result": False}])

    def test_dollar_result_of_partial_sales(self):
        """Each sale takes its part, with both methods, after a transfer."""
        for method, costs in (("average", (30, 30)), ("fifo", (20, 40))):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.instrument.write({"dollar": "ccl", "cost_method": method})
                self._rate(1000)
                self._rate(500, 1)
                self._operation("buy", 10, 2000)
                self._operation("buy", 10, 2000, days=1)
                sales = self._operation("sell", 10, 3000, days=1) + self._operation("sell", 10, 3000, days=1)
                self.assertEqual(tuple(sales.mapped("dollar_cost")), costs)
                self.assertEqual(sales.mapped("dollar_amount"), [60, 60])
                savepoint.rollback()

    def test_dollar_result_of_what_was_paid_in_dollars(self):
        """Those dollars are known: they are not calculated with a rate."""
        self.instrument.dollar = "mep"
        self._rate(1200, rate_type="mep")
        self._operation("buy", 20, 100, **self._foreign(1000))
        sales = self._operation("sell", 10, 100, **self._foreign(1200)) + self._operation("sell", 5, 120000)
        self.assertRecordValues(sales, [
            {"dollar_amount": 1000, "dollar_cost": 1000, "dollar_result": 0},
            {"dollar_amount": 500, "dollar_cost": 500, "dollar_result": 0}])
        self.env.flush_all()
        self.env.invalidate_all()
        for currency, cost in (("instrument", 500), ("mep", 416.67)):
            self.env.invalidate_all()
            line = self.env["investment.position.report"].with_context(
                investment_position_date=fields.Date.to_string(self.day), investment_position_currency=currency,
            ).search([("company_id", "=", self.company_a.id)])
            self.assertAlmostEqual(line.cost_display, cost)

    def test_dividend_with_a_sale_waiting(self):
        """The holding of the record date is not known until it is confirmed."""
        self._operation("buy", 100, 10)
        waiting = self._wait("sell", 80, days=2)
        self._operation("dividend", 100, 1, days=5, record_date=self.day + timedelta(days=1))
        with self.assertRaisesRegex(UserError, "waiting for the close"), self.env.cr.savepoint():
            self._operation("dividend", 100, 1, days=5, record_date=waiting.trade_date)
        with self.assertRaisesRegex(UserError, "waiting for the close"), self.env.cr.savepoint():
            self._operation("dividend", 100, 1, days=5)
        waiting.price = 12
        waiting.action_confirm()
        self._operation("dividend", 20, 1, days=5)

    def test_automatic_valuation_with_a_purchase_waiting(self):
        """A first purchase has no line that stops the valuation."""
        self.company_a.investment_valuation_mode = "auto"
        other = self.instrument.copy({"name": "Other", "ticker": "OTH1"})
        self._operation("buy", 100, 10)
        self._set_price(12)
        waiting = self._wait("buy", 10, instrument_id=other.id)
        valuation = self.env["investment.valuation"].create({"date": self.day})
        valuation.action_calculate()
        self.assertEqual(valuation.state, "draft")
        waiting.action_stop_waiting()
        valuation.action_calculate()
        self.assertEqual(valuation.state, "confirmed")

    def test_nothing_to_wait_for(self):
        self._operation("buy", 100, 10)
        with self.assertRaisesRegex(UserError, "nothing to wait for"), self.env.cr.savepoint():
            self._wait("sell", 10, 12)
        # A rate entered by the user is not replaced.
        self._official(1000, -1)
        with self.assertRaisesRegex(UserError, "nothing to wait for"), self.env.cr.savepoint():
            self._wait("sell", 10, 12, **self._foreign(1010))
        with self.assertRaisesRegex(UserError, "Only purchases and sales"), self.env.cr.savepoint():
            self._wait("transfer", 10, dest_account_id=self.bank_account.id)
        with self.assertRaisesRegex(UserError, "quantity must be greater"), self.env.cr.savepoint():
            self._wait("sell", 0)

    def test_official_rate_of_the_day(self):
        self._official(1000, -1)
        waiting = self._wait("buy", 10, 5, currency_id=self.foreign.id)
        self.assertEqual(waiting.rate, 0)
        self._official(1010, 1)
        self.assertEqual(waiting.rate, 0)
        rate = self._official(1020)
        self.assertAlmostEqual(waiting.rate, 1020)
        rate.unlink()
        self.assertEqual(waiting.rate, 0)

    def test_manual_values_win(self):
        waiting = self._wait("buy", 10)
        operator = waiting.with_user(self.users["operator"])
        self._set_price(50)
        self.assertEqual(waiting.price, 50)
        operator.price = 48
        self.assertFalse(waiting.is_price_pending)
        self.env["investment.price"].search([("instrument_id", "=", self.instrument.id)]).price = 51
        self.assertEqual(waiting.price, 48)
        operator.price = 0
        self.assertEqual(waiting.price, 51)
        operator.write({"external_ref": "B-77", **self._charges(5)})
        for vals in ({"quantity": 20}, {"trade_date": self.day + timedelta(days=1)}, {"operation_type": "sell"},
                     {"currency_id": self.foreign.id}):
            with self.assertRaisesRegex(UserError, "Take it back to draft"), self.env.cr.savepoint():
                operator.write(vals)
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            operator.write({"is_price_pending": False})
        with self.assertRaises(UserError), self.env.cr.savepoint():
            operator.unlink()
        operator.action_confirm()
        self._assert_books()

    def test_ambiguous_listing(self):
        """Two listings in the currency and none chosen: it is not guessed."""
        listings = self._listing(self.foreign, "TSTD") + self._listing(self.foreign, "TSTC")
        waiting = self._wait("buy", 10, **self._foreign(1000))
        for listing in listings:
            self.env["investment.price"].create({"listing_id": listing.id, "date": self.day, "price": 7})
        self.assertFalse(waiting.price)

    def test_later_operations_wait(self):
        self._operation("buy", 100, 10)
        self._operation("buy", 10, 10, account_id=self.bank_account.id)
        waiting = self._wait("sell", 10, days=2)
        with self.assertRaisesRegex(UserError, "waiting for the close"), self.env.cr.savepoint():
            self._operation("buy", 10, 11, days=3)
        with self.assertRaisesRegex(UserError, "waiting for the close"), self.env.cr.savepoint():
            self._operation("transfer", 1, days=3, account_id=self.bank_account.id, dest_account_id=self.broker_account.id)
        for vals in ({"operation_type": "split", "ratio_new": 2},
                     {"operation_type": "cost_change", "new_cost_method": "fifo", "new_cost_scope": "account", "reason": "x"}):
            with self.assertRaisesRegex(UserError, "waiting for the close"), self.env.cr.savepoint():
                self.env["investment.operation"].create({
                    "instrument_id": self.instrument.id, "trade_date": waiting.trade_date, **vals}).action_confirm()
        # Before it, the same day and in other accounts, everything goes on.
        self._operation("buy", 10, 11, days=1)
        self._operation("buy", 10, 11, days=2)
        self._operation("buy", 10, 11, days=3, account_id=self.bank_account.id)
        waiting.price = 12
        waiting.action_confirm()
        self._operation("buy", 10, 11, days=3)
        self._assert_books()

    def test_unified_cost_blocks_every_account(self):
        self.instrument.cost_scope = "company"
        self._operation("buy", 100, 10)
        self._wait("sell", 10, days=2)
        with self.assertRaisesRegex(UserError, "waiting for the close"):
            self._operation("buy", 10, 11, days=3, account_id=self.bank_account.id)

    def test_cancel_what_is_reserved(self):
        purchase = self._operation("buy", 100, 10)
        waiting = self._wait("sell", 10)
        with self.assertRaisesRegex(UserError, "reserved by sales"), self.env.cr.savepoint():
            purchase.action_cancel()
        waiting.action_stop_waiting()
        purchase.action_cancel()
        self._assert_books()

    def test_cancel_split_while_waiting(self):
        self._operation("buy", 100, 10)
        split = self.env["investment.operation"].create({
            "operation_type": "split", "instrument_id": self.instrument.id, "trade_date": self.day, "ratio_new": 2})
        split.action_confirm()
        self._wait("sell", 10)
        with self.assertRaisesRegex(UserError, "waiting for the close"):
            split.action_cancel()

    def test_valuation_waits(self):
        self._operation("buy", 100, 10)
        waiting = self._wait("sell", 10, days=2)
        self._set_price(12, 1)
        before = self.env["investment.valuation"].create({"date": self.day + timedelta(days=1)})
        before.action_calculate()
        self.assertFalse(before.line_ids.issue or before.has_waiting)
        valuation = self.env["investment.valuation"].create({"date": self.day + timedelta(days=2)})
        valuation.action_calculate()
        self.assertRecordValues(valuation.line_ids, [{"issue": "waiting", "result": 0}])
        self.assertTrue(valuation.has_waiting)
        with self.assertRaisesRegex(UserError, "waits for the close"), self.env.cr.savepoint():
            valuation.action_confirm()
        waiting.price = 12
        waiting.action_confirm()
        with self.assertRaisesRegex(UserError, "Calculate the valuation again"), self.env.cr.savepoint():
            valuation.action_confirm()
        valuation.action_calculate()
        valuation.action_confirm()
        self._assert_books()
        # And the other way round: not before what is already valued.
        with self.assertRaisesRegex(UserError, "was valued"):
            self._wait("sell", 10, days=2)

    def test_the_dollar_is_fixed_while_waiting(self):
        self.instrument.dollar = "ccl"
        waiting = self._wait("buy", 10, 5, currency_id=self.foreign.id)
        self.instrument.dollar = "mep"
        self.assertRecordValues(self.instrument, [{"effective_dollar": "ccl", "dollar_source": "operations"}])
        self._rate(1200, rate_type="mep")
        self.assertFalse(waiting.rate)
        self._rate(1300)
        waiting.action_confirm()
        self.assertEqual((waiting.rate, self._pool(self.broker_account).dollar), (1300, "ccl"))

    def test_position_with_the_dollar_of_each_instrument(self):
        other = self.instrument.copy({"name": "Other", "ticker": "OTH1"})
        self.instrument.dollar = "ccl"
        self._official(1000)
        self._rate(1250)
        for instrument in self.instrument + other:
            self._operation("buy", 10, 1000, instrument_id=instrument.id)
        self._wait("sell", 1)
        self.env.flush_all()
        self.env.invalidate_all()
        Report = self.env["investment.position.report"].with_context(
            investment_position_date=fields.Date.to_string(self.day), investment_position_currency="instrument",
            allowed_company_ids=self.company_a.ids)
        costs = {line.instrument_id: line.cost_display for line in Report.search([("company_id", "=", self.company_a.id)])}
        self.assertEqual(costs, {self.instrument: 8, other: 10})
        self.assertIn("waiting for the close", Report.action_open_position()["params"]["message"])

    def test_waiting_of_another_company(self):
        """The rate of a company never completes the operations of another."""
        self.instrument.dollar = "ccl"
        waiting = self._wait("buy", 10, 5, currency_id=self.foreign.id)
        self.env["investment.fx.rate"].create({
            "company_id": self.company_b.id, "rate_type": "ccl", "rate": 900, "date": self.day})
        self.assertFalse(waiting.rate)
        self._rate(1300).with_user(self.users["accountant"])
        self.assertEqual(waiting.rate, 1300)
