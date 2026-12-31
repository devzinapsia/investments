from itertools import product

from odoo.exceptions import UserError
from odoo.fields import Command
from odoo.tests import tagged

from .common import BondCommon

STATE_FIELDS = ["quantity", "cost", "adjustment", "amount_currency", "adjustment_currency", "currency_id", "last_operation_id"]
RULES = list(product(("average", "fifo"), ("account", "company")))


@tagged("post_install", "-at_install")
class TestBondAmortizedCost(BondCommon):
    """Cases of section 13 of the design. The purchase is on ``self.day``."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        data = cls.company_data
        cls.interest = data["default_account_revenue"]
        cls.expense = data["default_account_expense"]
        Account = cls.env["account.account"].with_company(cls.company_a)
        cls.sale_gain, cls.exchange = Account.create([
            {"name": "Test %s" % code, "code": code, "account_type": "income_other"} for code in ("TSG", "TEX")])
        cls.profile = cls._create_profile(data, "Held to maturity")
        cls.profile.write({
            "measurement_method": "amortized_cost", "sale_gain_account_id": cls.sale_gain.id,
            "sale_loss_account_id": cls.sale_gain.id, "exchange_gain_account_id": cls.exchange.id,
            "exchange_loss_account_id": cls.exchange.id})

    def _amortized(self, rows, ticker="AMC", **vals):
        """:param rows: tuples of (days, income, amortization)"""
        bond = self._bond([(self._day(days), *amounts) for days, *amounts in rows], ticker, **vals)
        bond.with_company(self.company_a).profile_id = self.profile
        return bond

    def _set_rates(self, *rates):
        """:param rates: tuples of (days, rate) of the foreign currency"""
        self.env["res.currency.rate"].search([("currency_id", "=", self.foreign.id)]).unlink()
        self.env["res.currency.rate"].create([{
            "currency_id": self.foreign.id, "company_id": self.company_a.id, "name": self._day(days),
            "inverse_company_rate": rate} for days, rate in rates])

    def _trade(self, bond, kind, quantity, price=0.0, days=0, **vals):
        return self._operation(kind, quantity, price, days, **{
            "instrument_id": bond.id, "currency_id": bond.currency_id.id, **vals})

    def _value(self, days, confirm=True):
        valuation = self.env["investment.valuation"].create({"company_id": self.company_a.id, "date": self._day(days)})
        valuation.action_calculate()
        if confirm:
            valuation.action_confirm()
        return valuation

    def _collect(self, bond, days, confirm=True, **vals):
        payment = bond.payment_ids.filtered(lambda item: item.payment_date == self._day(days))
        collection = self.env["investment.bond.collection"].create({"payment_id": payment.id})
        if vals:
            collection.line_ids.write(vals)
        if confirm:
            collection.action_confirm()
        return collection

    def _book(self, bond):
        self.env.flush_all()
        self.env.invalidate_all()
        return round(sum(self.env["investment.cost.pool"].search([("instrument_id", "=", bond.id)]).mapped("book_value")), 2)

    def _balance(self, account, moves):
        return round(-sum(moves.line_ids.filtered(lambda line: line.account_id == account).mapped("balance")), 2)

    def _state(self):
        self.env.flush_all()
        self.env.invalidate_all()
        # The pools without operations are the ones of a cancelled purchase.
        return (
            [item for item in self.env["investment.cost.pool"].search([]).read(STATE_FIELDS) if item["last_operation_id"]],
            self.env["investment.lot"].search([("remaining_quantity", "!=", 0)]).read([
                "remaining_quantity", "remaining_cost", "remaining_adjustment", "remaining_amount_currency",
                "remaining_adjustment_currency"]))

    def _set_rule(self, bond, method, scope):
        bond.write({"cost_method": method, "cost_scope": scope})

    def _check_undo(self, steps):
        """Cancel everything in reverse: each state must be the same as before.

        :param steps: list of functions that return what has to be undone
        """
        states, records = [], []
        for step in steps:
            states.append(self._state())
            records.append(step())
            self._assert_books()
        for state, record in zip(reversed(states), reversed(records)):
            getattr(record, "action_reverse" if record._name == "investment.valuation" else "action_cancel")()
            self.assertEqual(self._state(), state)
            self._assert_books()

    # ------------------------------------------------------------------
    # Rate, valuation and collection
    # ------------------------------------------------------------------
    def test_b_09_zero_coupon(self):
        for method, scope in RULES:
            with self.subTest(method=method, scope=scope), self.env.cr.savepoint() as savepoint:
                bond = self._amortized([(730, 0, 100)])
                self._set_rule(bond, method, scope)
                buy = self._trade(bond, "buy", 100000, 80)
                self.assertTrue(buy.has_effective_rate)
                self.assertAlmostEqual(buy.effective_rate, 11.8034, 4)
                valuation = self._value(365)
                line = valuation.line_ids
                self.assertEqual((self._book(bond), line.price_result, line.fx_result), (89442.72, 9442.72, 0))
                self.assertAlmostEqual(line.effective_rate, 11.8034, 4)
                self.assertEqual(self._balance(self.interest, valuation.move_ids), 9442.72)
                self._assert_books()
                collection = self._collect(bond, 730)
                operation = collection.line_ids.operation_id
                self.assertEqual((operation.accrual_amount, operation.sale_result), (10557.28, 0))
                self.assertEqual(self._balance(self.interest, operation.move_ids), 10557.28)
                self.assertFalse(operation.result_move_id)
                self.assertEqual(self._book(bond), 0)
                self._assert_books()
                savepoint.rollback()

    def test_b_10_sale_accrues_first(self):
        for method, scope in RULES:
            with self.subTest(method=method, scope=scope), self.env.cr.savepoint() as savepoint:
                bond = self._amortized([(730, 0, 100)])
                self._set_rule(bond, method, scope)
                self._trade(bond, "buy", 100000, 80)
                before = self._state()
                sale = self._trade(bond, "sell", 50000, 92, 365, confirm=False)
                self.assertAlmostEqual(sale.estimated_result, 1278.64, 2)
                sale.action_confirm()
                self.assertEqual((sale.accrual_amount, sale.sale_result), (9442.72, 1278.64))
                self.assertEqual(sale.accrual_move_id.investment_role, "accrual")
                self.assertEqual(sale.accrual_move_id.date, sale.trade_date)
                self.assertEqual(self._balance(self.interest, sale.move_ids), 9442.72)
                self.assertEqual(self._balance(self.sale_gain, sale.move_ids), 1278.64)
                self.assertEqual(self._book(bond), 44721.36)
                self._assert_books()
                sale.action_cancel()
                self.assertEqual(self._state(), before)
                self.assertEqual(sale.accrual_move_id.reversal_move_ids.state, "posted")
                self._assert_books()
                savepoint.rollback()

    def test_b_11_income(self):
        bond = self._amortized([(365, 10, 0), (730, 10, 100)])
        self._trade(bond, "buy", 100000, 95)
        collection = self._collect(bond, 365)
        operation = collection.line_ids.operation_id
        self.assertEqual((operation.accrual_amount, operation.sale_result), (12347.45, 0))
        self.assertEqual(self._book(bond), 97347.45)
        # All the credit note is the investment: the interest was already booked.
        self.assertEqual(self._balance(self.asset_account, operation.asset_move_id), 10000)
        self.assertEqual(self._balance(self.interest, operation.move_ids), 12347.45)
        self.assertEqual(self._collect(bond, 730).line_ids.operation_id.accrual_amount, 12652.55)
        self.assertEqual(self._book(bond), 0)
        self._assert_books()

    def test_b_12_amortization(self):
        for method, scope in RULES:
            with self.subTest(method=method, scope=scope), self.env.cr.savepoint() as savepoint:
                bond = self._amortized([(365, 10, 50), (730, 5, 50)])
                self._set_rule(bond, method, scope)
                self._trade(bond, "buy", 60000, 98)
                self._trade(bond, "buy", 40000, 98, account_id=self.bank_account.id)

                def _first(bond=bond):
                    collection = self._collect(bond, 365)
                    operations = collection.line_ids.operation_id
                    self.assertAlmostEqual(sum(operations.mapped("accrual_amount")), 11309.52, 2)
                    self.assertAlmostEqual(sum(operations.mapped("sale_result")), 0, 2)
                    self.assertAlmostEqual(self._book(bond), 49309.52, 2)
                    pools = self.env["investment.cost.pool"].search([("instrument_id", "=", bond.id)])
                    self.assertAlmostEqual(sum(pools.mapped("cost")), 49000, 2)
                    return collection

                def _second(bond=bond):
                    collection = self._collect(bond, 730)
                    self.assertAlmostEqual(
                        sum(collection.line_ids.operation_id.mapped("accrual_amount")), 5690.48, 2)
                    self.assertEqual(self._book(bond), 0)
                    return collection

                self._check_undo([_first, _second])
                savepoint.rollback()

    def test_b_23_other_amount_collected(self):
        for income, difference in ((9900, -100), (10150, 150)):
            with self.subTest(income=income), self.env.cr.savepoint() as savepoint:
                bond = self._amortized([(365, 10, 0), (730, 10, 100)])
                self._trade(bond, "buy", 100000, 95)
                operation = self._collect(bond, 365, income_amount=income).line_ids.operation_id
                self.assertEqual((operation.sale_result, self._book(bond)), (difference, 97347.45))
                account = self.interest if difference > 0 else self.expense
                self.assertEqual(self._balance(account, operation.result_move_id), difference)
                self._assert_books()
                savepoint.rollback()

    def test_big_holding(self):
        """From about 280 million on, the rounding of Odoo adds units."""
        for method, scope in RULES:
            for quantity in (300000000, 1000000000, 9000000000):
                with self.subTest(method=method, scope=scope, quantity=quantity), self.env.cr.savepoint() as savepoint:
                    bond = self._amortized([(365, 10, 50), (730, 5, 50)])
                    self._set_rule(bond, method, scope)
                    self._check_undo([
                        lambda: self._trade(bond, "buy", quantity, 98),
                        lambda: self._trade(bond, "transfer", quantity / 4, days=90, dest_account_id=self.bank_account.id),
                        lambda: self._value(200),
                        lambda: self._collect(bond, 365),
                        lambda: self._trade(bond, "sell", quantity / 4, 52, 400, account_id=self.bank_account.id),
                        lambda: self._collect(bond, 730),
                    ])
                    savepoint.rollback()

    def test_monthly_valuations_give_the_same_interest(self):
        """The rate is calculated again from each value booked."""
        bond = self._amortized([(365, 10, 0), (730, 10, 100)])
        self._trade(bond, "buy", 100000000, 95)
        total = 0.0
        for days in range(30, 361, 30):
            total += self._value(days).result
        total += self._collect(bond, 365).line_ids.operation_id.accrual_amount
        # For each 100 nominals: 95 x² - 10 x - 110 = 0.
        self.assertAlmostEqual(total, 95000000 * ((10 + 41900 ** 0.5) / 190 - 1), 1)
        self.assertFalse(self._value(365, confirm=False).result)
        self._assert_books()

    def test_b_18_market_price_is_only_shown(self):
        bond = self._amortized([(730, 0, 100)])
        self._trade(bond, "buy", 100000, 80)
        self.assertFalse(self._position(365).has_market_value)
        self._set_price(95, 365, bond)
        valuation = self._value(365)
        self.assertEqual(self._book(bond), 89442.72)
        self.assertAlmostEqual(valuation.line_ids.price, 89.442719, 6)
        line = self._position(365)
        self.assertEqual((line.market_value, line.book_value), (95000, 89442.72))
        self.assertAlmostEqual(line.effective_rate, 11.8034, 3)
        # The rate of a past date is not known.
        self.assertFalse(self._position(100).has_effective_rate)

    def test_same_company_with_both_methods(self):
        """A bond to be sold keeps its market value."""
        held, traded = self._amortized([(730, 0, 100)]), self._bond([(self._day(730), 0, 100)], "TRD")
        for bond in (held, traded):
            self._trade(bond, "buy", 100000, 80)
            self._set_price(95, 365, bond)
        valuation = self._value(365)
        results = {line.instrument_id: line.result for line in valuation.line_ids}
        self.assertEqual(results, {held: 9442.72, traded: 15000})
        self.assertFalse(self._trade(traded, "sell", 1000, 96, 400).accrual_amount)
        self._assert_books()

    # ------------------------------------------------------------------
    # Several purchases, transfers and changes of the rule
    # ------------------------------------------------------------------
    def test_second_purchase(self):
        """With the average, a new rate for the holding; with FIFO, two."""
        for method, scope in RULES:
            with self.subTest(method=method, scope=scope), self.env.cr.savepoint() as savepoint:
                bond = self._amortized([(730, 0, 100)])
                self._set_rule(bond, method, scope)
                self._trade(bond, "buy", 100000, 80)
                second = self._trade(bond, "buy", 100000, 95, 365)
                self.assertEqual((second.accrual_amount, self._book(bond)), (9442.72, 184442.72))
                self._value(547)
                # 182 of 365 days: sqrt-like growth of each lot, or of both.
                share = 182 / 365
                expected = (
                    89442.72 * (100000 / 89442.72) ** share + 95000 * (100000 / 95000) ** share if method == "fifo"
                    else 184442.72 * (200000 / 184442.72) ** share)
                self.assertAlmostEqual(self._book(bond), expected, 1)
                if method == "fifo":
                    first = self.env["investment.lot"].search([("instrument_id", "=", bond.id)], order="id", limit=1)
                    self.assertAlmostEqual(
                        first.remaining_cost + first.remaining_adjustment, 89442.72 * (100000 / 89442.72) ** share, 1)
                self._assert_books()
                self._collect(bond, 730)
                self.assertEqual(self._book(bond), 0)
                self._assert_books()
                savepoint.rollback()

    def test_undo_a_whole_life(self):
        for method, scope in RULES:
            with self.subTest(method=method, scope=scope), self.env.cr.savepoint() as savepoint:
                bond = self._amortized([(365, 10, 50), (730, 5, 50)])
                self._set_rule(bond, method, scope)
                bank = {"account_id": self.bank_account.id}
                self._check_undo([
                    lambda: self._trade(bond, "buy", 100000, 98),
                    lambda: self._trade(bond, "buy", 30000, 101, 40, **bank),
                    lambda: self._value(60),
                    lambda: self._trade(bond, "transfer", 25000, days=90, dest_account_id=self.bank_account.id),
                    lambda: self._trade(bond, "sell", 40000, 104, 200),
                    lambda: self._collect(bond, 365),
                    lambda: self._value(400),
                    lambda: self._trade(bond, "sell", 10000, 51, 500, **bank),
                    lambda: self._collect(bond, 730),
                ])
                savepoint.rollback()

    def test_interest_survives_a_rebuild(self):
        """A unified transfer and a change of the rule have no net quantity."""
        for scope in ("account", "company"):
            with self.subTest(scope=scope), self.env.cr.savepoint() as savepoint:
                bond = self._amortized([(730, 0, 100)])
                self._set_rule(bond, "average", scope)
                self._trade(bond, "buy", 100000, 80)
                transfer = self._trade(bond, "transfer", 50000, days=365, dest_account_id=self.bank_account.id)
                self.assertEqual((transfer.accrual_amount, self._book(bond)), (9442.72, 89442.72))
                self.env["investment.cost.change"].create({
                    "instrument_ids": [Command.set(bond.ids)], "date": self._day(500), "cost_method": "fifo",
                    "cost_scope": "account" if scope == "company" else "company", "reason": "Test"}).action_change()
                change = self.env["investment.operation"].search([("operation_type", "=", "cost_change")], limit=1)
                expected = 80000 * (100000 / 80000) ** (500 / 730)
                self.assertAlmostEqual(self._book(bond), expected, 1)
                self.assertTrue(change.accrual_move_id)
                self._assert_books()
                state = self._state()
                self.env["investment.cost.pool"].search([]).sudo()._rebuild_from_ledger()
                self.assertEqual(self._state(), state)
                self._trade(bond, "sell", 100, 97, 600)
                self._assert_books()
                savepoint.rollback()

    def test_cancel_a_change_of_the_rule(self):
        for old, scope in RULES:
            with self.subTest(old=old, scope=scope), self.env.cr.savepoint() as savepoint:
                bond = self._amortized([(365, 10, 50), (730, 5, 50)])
                self._set_rule(bond, old, scope)

                def _change(bond=bond, old=old, scope=scope):
                    self.env["investment.cost.change"].create({
                        "instrument_ids": [Command.set(bond.ids)], "date": self._day(200), "reason": "Test",
                        "cost_method": "fifo" if old == "average" else "average",
                        "cost_scope": "company" if scope == "account" else "account"}).action_change()
                    change = self.env["investment.operation"].search([
                        ("operation_type", "=", "cost_change"), ("instrument_id", "=", bond.id)])
                    self.assertGreater(change.accrual_amount, 0)
                    return change

                changes = []
                self._check_undo([
                    lambda: self._trade(bond, "buy", 60000, 98),
                    lambda: self._trade(bond, "buy", 40000, 103, 50, account_id=self.bank_account.id),
                    lambda: changes.append(_change()) or changes[0],
                ])
                self.assertEqual(changes[0].accrual_move_id.reversal_move_ids.state, "posted")
                savepoint.rollback()

    # ------------------------------------------------------------------
    # Record date
    # ------------------------------------------------------------------
    def test_around_the_record_date(self):
        """What is bought after it does not wait for that payment; what is
        sold after it is still paid, and it is an income."""
        for method, scope in RULES:
            with self.subTest(method=method, scope=scope), self.env.cr.savepoint() as savepoint:
                bond = self._amortized([(365, 10, 0), (730, 10, 100)])
                self._set_rule(bond, method, scope)
                bond.payment_ids.sorted("payment_date")[0].record_date = self._day(355)
                self._trade(bond, "buy", 100000, 95)
                self._trade(bond, "buy", 50000, 98, 358)
                self._trade(bond, "sell", 20000, 98, 360)
                collection = self._collect(bond, 365)
                operation = collection.line_ids.operation_id
                self.assertEqual(collection.line_ids.quantity, 100000)
                # Average: 100,000 are still entitled. FIFO: the sale took 20,000 of the old lot.
                taken = 10000 if method == "average" else 8000
                lines = operation.ledger_ids.filtered(lambda line: not line.is_accrual)
                self.assertEqual(round(sum(lines.mapped("adjustment")), 2), -taken)
                self.assertEqual(operation.sale_result, 10000 - taken)
                self._assert_books()
                self.assertGreater(self._value(400).result, 0)
                self._collect(bond, 730)
                self.assertEqual(self._book(bond), 0)
                self._assert_books()
                savepoint.rollback()

    def test_account_sold_out_before_the_payment(self):
        """Unified cost: its collection takes no value, but it books the
        interest of the holding, that the other account does not repeat."""
        for method in ("average", "fifo"):
            for first, second in ((self.broker_account, self.bank_account), (self.bank_account, self.broker_account)):
                with self.subTest(method=method, sold=first.name), self.env.cr.savepoint() as savepoint:
                    bond = self._amortized([(365, 10, 0), (730, 10, 100)])
                    self._set_rule(bond, method, "company")
                    bond.payment_ids.sorted("payment_date")[0].record_date = self._day(355)
                    self._trade(bond, "buy", 100000, 95, account_id=first.id)
                    self._trade(bond, "buy", 100000, 95, account_id=second.id)
                    self._trade(bond, "sell", 100000, 104, 360, account_id=first.id)
                    before = self._book(bond)
                    expected = self._pool(None, bond)._get_accrued_interest(self._day(365))[0]["adjustment"]
                    state = self._state()
                    collection = self._collect(bond, 365)
                    operations = collection.line_ids.operation_id
                    self.assertEqual(len(operations), 2)
                    self.assertAlmostEqual(sum(operations.mapped("accrual_amount")), expected, 2)
                    self.assertEqual(sum(operations.mapped("sale_result")), 10000)
                    self.assertAlmostEqual(self._book(bond), before + expected - 10000, 2)
                    self._assert_books()
                    collection.action_cancel()
                    self.assertEqual(self._state(), state)
                    self._assert_books()
                    savepoint.rollback()

    # ------------------------------------------------------------------
    # Other currencies
    # ------------------------------------------------------------------
    def test_b_13_foreign_currency(self):
        for method, scope in RULES:
            with self.subTest(method=method, scope=scope), self.env.cr.savepoint() as savepoint:
                self._set_rates((0, 1000), (365, 1200), (500, 1300), (730, 1500))
                bond = self._amortized([(365, 10, 0), (730, 10, 100)], currency_id=self.foreign.id)
                self._set_rule(bond, method, scope)

                self._trade(bond, "buy", 100000, 95)
                collection = self._collect(bond, 365)
                operation = collection.line_ids.operation_id
                self.assertEqual(operation.accrual_amount, 14816940)
                self.assertEqual(self._balance(self.interest, operation.move_ids), 14816940)
                pool = self.env["investment.cost.pool"].search([("instrument_id", "=", bond.id)])
                self.assertEqual(pool.amount_currency + pool.adjustment_currency, 97347.45)
                # Only the exchange difference of what was collected.
                self.assertEqual(operation.sale_result, 0)
                self.assertAlmostEqual(
                    operation.fx_result, 12000000 - 10000 * (95000000 + 14816940) / 107347.45, 0)
                valuation = self._value(365)
                self.assertEqual(self._book(bond), round(97347.45 * 1200, 2))
                self.assertAlmostEqual(valuation.fx_result + operation.fx_result, 19000000, 2)
                self.assertFalse(valuation.price_result)
                self._assert_books()
                last = self._collect(bond, 730).line_ids.operation_id
                self.assertEqual((self._book(bond), last.sale_result), (0, 0))
                self._assert_books()
                savepoint.rollback()

    def test_b_13_valuation(self):
        """Interest at the rate of the date, and the exchange difference apart."""
        self._set_rates((0, 1000), (365, 1200))
        bond = self._amortized([(730, 0, 100)], currency_id=self.foreign.id)
        self._trade(bond, "buy", 100000, 80)
        valuation = self._value(365)
        self.assertEqual((valuation.price_result, valuation.fx_result), (round(9442.72 * 1200, 2), 16000000))
        self.assertEqual(self._balance(self.exchange, valuation.move_ids), 16000000)
        self._assert_books()

    def test_paid_in_company_currency(self):
        """The cost is kept in the currency of the bond."""
        for method in ("average", "fifo"):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self._set_rates((0, 1000), (365, 1200))
                bond = self._amortized([(730, 0, 100)], currency_id=self.foreign.id, listing_ids=[
                    Command.create({"code": "AMC", "currency_id": self.local.id})])
                self._set_rule(bond, method, "account")
                buy = self._trade(bond, "buy", 100000, 80000, currency_id=self.local.id)
                self.assertAlmostEqual(buy.effective_rate, 11.8034, 4)
                pool = self.env["investment.cost.pool"].search([("instrument_id", "=", bond.id)])
                self.assertRecordValues(pool, [{
                    "cost": 80000000, "currency_id": self.foreign.id, "amount_currency": 80000}])
                sale = self._trade(bond, "sell", 50000, 110000, 365, currency_id=self.local.id)
                self.assertEqual(sale.accrual_amount, round(9442.72 * 1200, 2))
                self.assertEqual(
                    sale.sale_result, round(55000000 - (80000000 + sale.accrual_amount) / 2, 2))
                self._assert_books()
                sale.action_cancel()
                buy.action_cancel()
                self._assert_books()
                savepoint.rollback()

    def test_without_rate(self):
        self._set_rates((200, 1000))
        bond = self._amortized([(730, 0, 100)], currency_id=self.foreign.id, listing_ids=[
            Command.create({"code": "AMC", "currency_id": self.local.id})])
        buy = self._trade(bond, "buy", 100000, 80000, currency_id=self.local.id, confirm=False)
        with self.assertRaisesRegex(UserError, "Load it first"), self.env.cr.savepoint():
            buy.action_confirm()

    def test_mep_dollar_gap(self):
        """What was paid over the dollar of the bond is booked only once."""
        # The foreign currency of the tests acts as the dollar.
        self.patch(self.env.registry["investment.fx.rate"], "_get_dollar", lambda rates: self.foreign.with_env(rates.env))
        gap_account = self.env["account.account"].create({
            "name": "Gap", "code": "TGAP1", "account_type": "income_other"})
        self.profile.dollar_gap_account_id = gap_account
        for days, rate in ((0, 1200), (365, 1300)):
            self.env["investment.fx.rate"].create({
                "company_id": self.company_a.id, "rate_type": "mep", "rate": rate, "date": self._day(days)})
        for method in ("average", "fifo"):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                bond = self._amortized([(730, 0, 100)], currency_id=self.foreign.id)
                bond.with_company(self.company_a).dollar = "mep"
                self._set_rule(bond, method, "account")
                self._trade(bond, "buy", 100000, 80, rate=1000)
                sale = self._trade(bond, "sell", 50000, 92, 365, rate=1300)
                self.assertRecordValues(sale, [{
                    "accrual_amount": 12275536, "dollar_gap_result": 8000000, "fx_result": 4000000, "sale_result": 1662232}])
                valuation = self._value(365)
                self.assertRecordValues(valuation, [{
                    "price_result": 0, "dollar_gap_result": 8000000, "fx_result": 4000000}])
                self.assertEqual(self._balance(gap_account, valuation.move_ids), 8000000)
                self._assert_books()
                savepoint.rollback()

    # ------------------------------------------------------------------
    # Opening balances and purchase charges
    # ------------------------------------------------------------------
    def test_b_17_opening_balance(self):
        for currency, rate in ((self.local, 1), (self.foreign, 1000)):
            with self.subTest(currency=currency.name), self.env.cr.savepoint() as savepoint:
                self._set_rates((0, 1000), (365, 1000))
                bond = self._amortized([(-100, 10, 20), (365, 8, 80)], currency_id=currency.id)
                opening = self._trade(
                    bond, "opening", 100000, 0, opening_cost=76000, rate=rate, opening_book_value=78571.43 * rate,
                    acquisition_date=self._day(-300))
                self.assertAlmostEqual(opening.effective_rate, 12, 4)
                self.assertFalse(opening.accrual_amount)
                collection = self._collect(bond, 365)
                operation = collection.line_ids.operation_id
                self.assertEqual((operation.accrual_amount, operation.sale_result), (9428.57 * rate, 0))
                self.assertEqual(self._book(bond), 0)
                self._assert_books()
                savepoint.rollback()

    def test_opening_balance_with_the_original_cost(self):
        """95,000 for a bond that has paid back 20 of 100: 76,000 are left."""
        for (currency, rate), book_value in product(((self.local, 1), (self.foreign, 1000)), (78571.43, 0)):
            with self.subTest(currency=currency.name, book_value=book_value), self.env.cr.savepoint() as savepoint:
                self._set_rates((0, 1000), (365, 1000))
                bond = self._amortized([(-100, 10, 20), (365, 8, 80)], currency_id=currency.id)
                opening = self._trade(
                    bond, "opening", 100000, 0, opening_cost=95000, is_original_cost=True, rate=rate,
                    opening_book_value=book_value * rate, acquisition_date=self._day(-300))
                pool = self._pool(self.broker_account, bond)
                self.assertEqual(pool.cost, 76000 * rate)
                self.assertAlmostEqual(pool.amount_currency + pool.adjustment_currency, book_value or 76000, 2)
                self.assertAlmostEqual(opening.effective_rate, 12 if book_value else 100 * (88 / 76 - 1), 4)
                self.assertAlmostEqual(opening.effective_rate, pool._get_effective_rate(), 4)
                self.assertEqual(self._collect(bond, 365).line_ids.operation_id.accrual_amount,
                                 (9428.57 if book_value else 12000) * rate)
                self.assertEqual(self._book(bond), 0)
                self._assert_books()
                savepoint.rollback()

    def test_opening_balance_at_other_rate(self):
        """Its cost and its book value match in the company currency, but not in dollars."""
        self._set_rates((0, 1000), (365, 1000))
        bond = self._amortized([(365, 0, 100)], currency_id=self.foreign.id)
        self._trade(bond, "opening", 100000, 0, opening_cost=100000, rate=800, opening_book_value=80000000)
        pool = self._pool(self.broker_account, bond)
        self.assertEqual(pool.amount_currency + pool.adjustment_currency, 80000)
        self.assertAlmostEqual(pool._get_effective_rate(), 25, 6)

    def test_charges_are_part_of_the_rate(self):
        self.broker_account.charges_mode = "per_operation"
        bond = self._amortized([(730, 0, 100)])
        self.profile.charge_product_ids = self.charge_product
        buy = self._trade(bond, "buy", 100000, 79, confirm=False, **self._charges(1000))
        self.assertAlmostEqual(buy.effective_rate, 11.8034, 4)
        buy.action_confirm()
        self.assertAlmostEqual(buy.effective_rate, 11.8034, 4)
        self._value(365)
        self.assertEqual(self._book(bond), 89442.72)
        self._assert_books()

    # ------------------------------------------------------------------
    # Schedule
    # ------------------------------------------------------------------
    def test_example_of_the_manual(self):
        """docs/knowledge/articles/33_costo_amortizado.html"""
        bond = self._amortized([(45, 2, 10), (227, 2, 90)])
        buy = self._trade(bond, "buy", 100000, 96)
        self.assertAlmostEqual(buy.effective_rate, 15.2907, 4)
        self.assertEqual(self._value(30).result, 1129.29)
        self.assertEqual(self._collect(bond, 45).line_ids.operation_id.accrual_amount, 569.62)
        self.assertEqual((self._value(61).result, self._book(bond)), (536.19, 86235.10))
        self.assertEqual(self._collect(bond, 227).line_ids.operation_id.accrual_amount, 5764.90)
        self.assertEqual(self._book(bond), 0)

    def test_change_of_the_schedule(self):
        """What was booked stays. The rate starts again from that value."""
        bond = self._amortized([(730, 0, 100)])
        self._trade(bond, "buy", 100000, 80)
        self._value(365)
        bond.payment_ids.write({"payment_date": self._day(1095)})
        self.assertEqual(self._book(bond), 89442.72)
        self._value(730)
        self.assertAlmostEqual(self._book(bond), 89442.72 * (100000 / 89442.72) ** 0.5, 2)
        self._assert_books()

    def test_negative_rate(self):
        bond = self._amortized([(365, 0, 100)])
        buy = self._trade(bond, "buy", 100000, 102)
        self.assertAlmostEqual(buy.effective_rate, -1.9608, 4)
        operation = self._collect(bond, 365).line_ids.operation_id
        self.assertEqual((operation.accrual_amount, self._book(bond)), (-2000, 0))
        self.assertEqual(self._balance(self.expense, operation.accrual_move_id), -2000)
        self._assert_books()

    def test_incomplete_schedule(self):
        bond = self._amortized([(365, 5, 50), (730, 5, 40)])
        for kind in ("buy", "opening"):
            with self.assertRaisesRegex(UserError, "not complete"), self.env.cr.savepoint():
                self._trade(bond, kind, 1000, 90)
        last = bond.payment_ids.sorted("payment_date")[1]
        last.amortization_amount = 50
        self._trade(bond, "buy", 100000, 90)
        last.amortization_amount = 40
        valuation = self._value(100, confirm=False)
        self.assertEqual(valuation.line_ids.issue, "schedule")
        with self.assertRaises(UserError), self.env.cr.savepoint():
            valuation.action_confirm()
        with self.assertRaisesRegex(UserError, "not complete"), self.env.cr.savepoint():
            self._trade(bond, "sell", 1000, 90, 100)
        valuation.line_ids.write({"is_excluded": True, "exclusion_reason": "Test"})

    def test_bought_after_the_last_record_date(self):
        bond = self._amortized([(365, 5, 100)])
        bond.payment_ids.record_date = self._day(355)
        with self.assertRaisesRegex(UserError, "no payments left"), self.env.cr.savepoint():
            self._trade(bond, "buy", 1000, 100, 360)

    def test_opening_in_other_currency(self):
        self._set_rates((0, 1000))
        bond = self._amortized([(730, 0, 100)], currency_id=self.foreign.id)
        with self.assertRaisesRegex(UserError, "loaded in its currency"), self.env.cr.savepoint():
            self._trade(bond, "opening", 1000, 80000, currency_id=self.local.id)

    def test_draft_entries(self):
        self.company_a.investment_posting_mode = "draft"
        bond = self._amortized([(730, 0, 100)])
        buy = self._trade(bond, "buy", 100000, 80)
        buy.asset_move_id.action_post()
        sale = self._trade(bond, "sell", 50000, 92, 365)
        self.assertEqual(sale.accrual_move_id.state, "draft")
        self._assert_books()
        sale.action_cancel()
        self._assert_books()

    def test_lock_date(self):
        """The interest is booked on the trade date, also for a transfer."""
        bond = self._amortized([(730, 0, 100)])
        self._trade(bond, "buy", 100000, 80)
        self.company_a.fiscalyear_lock_date = self._day(200)
        for kind, vals in (("sell", {}), ("transfer", {"dest_account_id": self.bank_account.id})):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                self._trade(bond, kind, 1000, 0 if vals else 90, 100, **vals)

    def test_solver(self):
        Pool = self.env["investment.cost.pool"]
        self.assertIsNone(Pool._solve_rate(100, []))
        self.assertIsNone(Pool._solve_rate(0, [(1, 100)]))
        # Days before the maturity: a huge rate, that is not shown.
        rate = Pool._solve_rate(50, [(1 / 365, 100)])
        self.assertIsNone(Pool._get_annual_percent(rate))
        self.assertAlmostEqual(Pool._get_annual_percent(Pool._solve_rate(100, [(1, 112)])), 12, 9)

    # ------------------------------------------------------------------
    # Rights
    # ------------------------------------------------------------------
    def test_operator_and_attacks(self):
        """The operator only confirms: the interest and its entry are of the flow."""
        bond = self._amortized([(730, 0, 100)])
        self._set_rule(bond, "fifo", "account")
        self._trade(bond, "buy", 100000, 80)
        operator = self.users["operator"]
        sale = self._trade(bond, "sell", 50000, 92, 365, confirm=False).with_user(operator)
        self.assertAlmostEqual(sale.estimated_result, 1278.64, 2)
        sale.action_confirm()
        self.assertEqual((sale.accrual_amount, sale.sale_result), (9442.72, 1278.64))
        move, adjustment = sale.sudo().accrual_move_id, sale.sudo().lot_adjustment_ids
        self.assertTrue(move and adjustment)
        for role in ("operator", "accountant", "admin"):
            user = self.users[role]
            for action in (
                lambda user=user: adjustment.with_user(user).write({"adjustment": 1}),
                lambda user=user: adjustment.with_user(user).unlink(),
                lambda user=user: sale.sudo().ledger_ids.filtered("is_accrual").with_user(user).write({"is_accrual": False}),
            ):
                # AccessError, or the ledger refusing any change.
                with self.assertRaises(UserError), self.env.cr.savepoint():
                    action()
        move = move.with_env(self.env)
        for action in (move.button_draft, move._reverse_moves, lambda: move.write({"date": self._day(400)})):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                action()
        # The other company sees none of it.
        reader = self.users["reader"]
        reader.write({"company_ids": [Command.set(self.company_b.ids)], "company_id": self.company_b.id})
        self.assertFalse(self.env["investment.lot.adjustment"].with_user(reader).search([("id", "in", adjustment.ids)]))
