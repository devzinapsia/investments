from datetime import timedelta
from types import SimpleNamespace

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from .common import InvestmentCommon


@tagged("post_install", "-at_install")
class TestPayment(InvestmentCommon):
    """Income and amortization of a security, and what other asset modules
    extend. 100,000 units at 62 per 100, as in the design of the bonds."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()
        cls.type_test.price_base = 100
        cls.instrument.price_base = 100

    def _payment(self, income, amortization, ratio, quantity=100000, days=10, confirm=True, **vals):
        payment = self.env["investment.operation"].sudo().create({
            "operation_type": "payment", "account_id": self.broker_account.id, "instrument_id": self.instrument.id,
            "trade_date": self.day + timedelta(days=days), "quantity": quantity, "income_amount": income,
            "amortization_amount": amortization, "amortization_ratio": ratio,
            "currency_id": self.company_a.currency_id.id, **vals})
        if confirm:
            payment.action_confirm()
        return payment

    def _valuation(self, days):
        valuation = self.env["investment.valuation"].create({
            "company_id": self.company_a.id, "date": self.day + timedelta(days=days)})
        valuation.action_calculate()
        valuation.action_confirm()
        return valuation

    def _state(self):
        self.env.flush_all()
        self.env.invalidate_all()
        return (
            self.env["investment.cost.pool"].search([]).read([
                "quantity", "cost", "adjustment", "currency_id", "amount_currency", "adjustment_currency", "last_operation_id"]),
            self.env["investment.lot"].search([]).read([
                "remaining_quantity", "remaining_cost", "remaining_adjustment", "remaining_amount_currency",
                "remaining_adjustment_currency"]))

    def _position(self, days, currency="company"):
        self.env.flush_all()
        self.env.invalidate_all()
        return self.env["investment.position.report"].with_context(
            investment_position_date=fields.Date.to_string(self.day + timedelta(days=days)),
            investment_position_currency=currency,
        ).search([("company_id", "=", self.company_a.id)]).sorted(lambda line: line.account_id.id)

    def _valued_holding(self):
        """Cost 60,000 and book value 62,000."""
        self._operation("buy", 100000, 60)
        self._set_price(62, days=5)
        self._valuation(5)

    # ------------------------------------------------------------------
    # Amortization
    # ------------------------------------------------------------------
    def test_b_03_income_and_amortization(self):
        for method in ("average", "fifo"):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.instrument.cost_method = method
                self._valued_holding()
                payment = self._payment(2000, 10000, 0.1)
                self.assertRecordValues(payment, [{
                    "state": "confirmed", "gross_amount": 12000, "cost_amount": 6000, "adjustment_amount": 200,
                    "sale_result": 3800, "original_result": 4000}])
                pool = self._pool(self.broker_account)
                self.assertRecordValues(pool, [{"quantity": 100000, "book_value": 55800, "cost": 54000}])
                self.assertEqual(payment.asset_move_id.move_type, "in_refund")
                self.assertEqual(payment.asset_move_id.amount_total, 12000)
                income = payment.move_ids.line_ids.filtered(
                    lambda line: line.account_id == self.profile_a.interest_income_account_id)
                self.assertEqual(sum(income.mapped("balance")), -5800)
                self._assert_books()
                self._set_price(54, days=20)
                self.assertEqual(self._valuation(20).result, -1800)
                self._assert_books()
                savepoint.rollback()

    def test_b_04_two_accounts_with_unified_cost(self):
        for method in ("average", "fifo"):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.instrument.write({"cost_scope": "company", "cost_method": method})
                self._operation("buy", 60000, 60)
                self._operation("buy", 40000, 60, account_id=self.bank_account.id)
                self._set_price(62, days=5)
                self._valuation(5)
                before = self._state()
                one = self._payment(1200, 6000, 0.1, 60000)
                two = self._payment(800, 4000, 0.1, 40000, account_id=self.bank_account.id)
                self.assertEqual((one.sale_result, two.sale_result), (2280, 1520))
                self.assertRecordValues(self._pool(), [{"quantity": 100000, "book_value": 55800}])
                self._assert_books()
                # Any order gives the same.
                (two | one).action_cancel()
                self.assertEqual(self._state(), before)
                two = self._payment(800, 4000, 0.1, 40000, account_id=self.bank_account.id)
                one = self._payment(1200, 6000, 0.1, 60000)
                self.assertEqual((one.sale_result, two.sale_result), (2280, 1520))
                with self.assertRaisesRegex(UserError, "already has a payment"), self.env.cr.savepoint():
                    self._payment(1200, 6000, 0.1, 60000)
                self._assert_books()
                savepoint.rollback()

    def test_b_05_last_payment(self):
        for method, scope in (("average", "account"), ("fifo", "account"), ("average", "company"), ("fifo", "company")):
            with self.subTest(method=method, scope=scope), self.env.cr.savepoint() as savepoint:
                self.instrument.write({"cost_scope": scope, "cost_method": method})
                self._valued_holding()
                before = self._state()
                payment = self._payment(1000, 100000, 1)
                self.assertEqual(payment.sale_result, 38000)
                self.assertRecordValues(self._pool(self.broker_account if scope == "account" else None), [
                    {"quantity": 0, "cost": 0, "adjustment": 0}])
                self.assertFalse(self._position(10))
                with self.assertRaisesRegex(UserError, "already has a payment"), self.env.cr.savepoint():
                    self._payment(1000, 100000, 1)
                self._assert_books()
                payment.action_cancel()
                self.assertEqual(self._state(), before)
                self._assert_books()
                savepoint.rollback()

    def test_purchase_after_the_record_date(self):
        """Not paid: with FIFO it keeps its cost, and the average mixes it."""
        for method, taken in (("fifo", 6200), ("average", 5933.33)):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.instrument.cost_method = method
                self._operation("buy", 100000, 62)
                self._operation("buy", 50000, 54, days=9)
                before = self._state()
                payment = self._payment(2000, 10000, 0.1, record_date=self.day + timedelta(days=8))
                self.assertAlmostEqual(payment.cost_amount, taken, 2)
                if method == "fifo":
                    self.assertEqual(payment.consumption_ids.lot_id.mapped("cost"), [62000])
                self._assert_books()
                payment.action_cancel()
                self.assertEqual(self._state(), before)
                savepoint.rollback()

    def test_sold_and_bought_again(self):
        """What is bought again is new: only 60,000 of the 100,000 are left."""
        for method, taken in (("fifo", 3720), ("average", 3528)):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.instrument.cost_method = method
                self._operation("buy", 100000, 62)
                self._operation("sell", 40000, 62, days=8)
                self._operation("buy", 40000, 54, days=9)
                payment = self._payment(2000, 10000, 0.1, record_date=self.day + timedelta(days=7))
                self.assertAlmostEqual(payment.cost_amount, taken, 2)
                self.assertAlmostEqual(payment.sale_result, 10000 - taken, 2)
                self._assert_books()
                savepoint.rollback()

    def test_unified_fifo_with_the_oldest_lots_sold_by_other_account(self):
        self.instrument.write({"cost_scope": "company", "cost_method": "fifo"})
        self._operation("buy", 60000, 60)
        self._operation("buy", 40000, 70, days=1, account_id=self.bank_account.id)
        # The second account buys after the record date and sells: the lots
        # that leave are the oldest ones, of the first account.
        self._operation("buy", 50000, 80, days=8, account_id=self.bank_account.id)
        self._operation("sell", 50000, 80, days=9, account_id=self.bank_account.id)
        before = self._state()
        record = {"record_date": self.day + timedelta(days=7)}
        # 10,000 at 60 and 40,000 at 70 are left of the record date.
        one = self._payment(0, 6000, 0.1, 60000, **record)
        two = self._payment(0, 4000, 0.1, 40000, account_id=self.bank_account.id, **record)
        self.assertEqual((one.cost_amount, two.cost_amount), (2040, 1360))
        self._assert_books()
        (one | two).action_cancel()
        self.assertEqual(self._state(), before)
        two = self._payment(0, 4000, 0.1, 40000, account_id=self.bank_account.id, **record)
        one = self._payment(0, 6000, 0.1, 60000, **record)
        self.assertEqual((one.cost_amount, two.cost_amount), (2040, 1360))
        self._assert_books()

    def test_bought_and_sold_after_the_record_date(self):
        """The account never had less than the 100,000 of the record date."""
        # With FIFO, the sale took half of the old lot.
        for method, taken in (("average", 6200), ("fifo", 3100)):
            for ratio in (0.1, 1):
                with self.subTest(method=method, ratio=ratio), self.env.cr.savepoint() as savepoint:
                    self.instrument.cost_method = method
                    self._operation("buy", 100000, 62)
                    self._operation("buy", 50000, 62, days=8)
                    self._operation("sell", 50000, 62, days=9)
                    before = self._state()
                    payment = self._payment(2000, 100000 * ratio, ratio, record_date=self.day + timedelta(days=7))
                    self.assertEqual(payment.cost_amount, taken if ratio < 1 else 62000)
                    self.assertEqual(self._pool(self.broker_account).quantity, 100000 if ratio < 1 else 0)
                    self._assert_books()
                    payment.action_cancel()
                    self.assertEqual(self._state(), before)
                    savepoint.rollback()

    def test_everything_sold_after_the_record_date(self):
        record = {"record_date": self.day + timedelta(days=7)}
        for method in ("average", "fifo"):
            for ratio in (0.1, 1):
                with self.subTest(method=method, ratio=ratio), self.env.cr.savepoint() as savepoint:
                    self.instrument.cost_method = method
                    self._operation("buy", 100000, 62)
                    self._operation("sell", 100000, 62, days=8)
                    before = self._state()
                    payment = self._payment(2000, 10000, ratio, **record)
                    self.assertEqual((payment.cost_amount, payment.sale_result), (0, 10000))
                    self._assert_books()
                    payment.action_cancel()
                    self.assertEqual(self._state(), before)
                    savepoint.rollback()

    def test_last_payment_with_later_purchases(self):
        self._operation("buy", 100000, 62)
        self._operation("buy", 100, 62, days=9)
        with self.assertRaisesRegex(UserError, "after the record date"):
            self._payment(2000, 100000, 1, record_date=self.day + timedelta(days=8))

    def test_cost_change_after_the_record_date(self):
        """It rewrites the lots, and none of them is a sale nor a purchase."""
        for old, new in (("average", "fifo"), ("fifo", "average")):
            with self.subTest(new=new), self.env.cr.savepoint() as savepoint:
                self.instrument.cost_method = old
                self._operation("buy", 100000, 62)
                self.env["investment.operation"].create({
                    "operation_type": "cost_change", "instrument_id": self.instrument.id,
                    "trade_date": self.day + timedelta(days=9), "new_cost_method": new, "new_cost_scope": "company",
                    "reason": "Test"}).action_confirm()
                payment = self._payment(2000, 10000, 0.1, record_date=self.day + timedelta(days=8))
                self.assertEqual(payment.cost_amount, 6200)
                self._assert_books()
                savepoint.rollback()

    def test_last_payment_with_unified_cost(self):
        """With FIFO each account takes the oldest lots, as a sale does: the
        order changes the part of each one, never the total."""
        for method, results in (("average", (21600, 14400)), ("fifo", (24000, 12000))):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.instrument.write({"cost_scope": "company", "cost_method": method})
                self._operation("buy", 60000, 60)
                self._operation("buy", 40000, 70, days=1, account_id=self.bank_account.id)
                before = self._state()
                one = self._payment(0, 60000, 1, 60000)
                two = self._payment(0, 40000, 1, 40000, account_id=self.bank_account.id)
                self.assertEqual((one.sale_result, two.sale_result), results)
                self.assertRecordValues(self._pool(), [{"quantity": 0, "cost": 0}])
                self._assert_books()
                (one | two).action_cancel()
                self.assertEqual(self._state(), before)
                self._assert_books()
                savepoint.rollback()

    def test_b_06_cancel(self):
        for method in ("average", "fifo"):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.instrument.cost_method = method
                self._operation("buy", 33333, 57.13)
                self._operation("buy", 66667, 61.77, days=1)
                self._set_price(62.31, days=5)
                self._valuation(5)
                before = self._state()
                payment = self._payment(2000, 7000, 0.07)
                self._assert_books()
                self.assertNotEqual(self._state(), before)
                payment.action_cancel()
                self.assertEqual(self._state(), before)
                self.assertEqual(payment.state, "cancelled")
                self._assert_books()
                savepoint.rollback()

    def test_income_alone_keeps_the_order(self):
        """It does not change the holding, but nothing can go before it."""
        self._valued_holding()
        with self.assertRaisesRegex(UserError, "was valued on"), self.env.cr.savepoint():
            self._payment(2000, 0, 0, days=5)
        payment = self._payment(2000, 0, 0)
        self.assertRecordValues(payment, [{"cost_amount": 0, "sale_result": 0, "result_move_id": False}])
        self.assertRecordValues(self._pool(self.broker_account), [{"book_value": 62000, "last_operation_id": payment.id}])
        with self.assertRaisesRegex(UserError, "already has an operation"), self.env.cr.savepoint():
            self._operation("buy", 100, 60, days=8)
        self._assert_books()

    def test_units_sold_after_the_record_date(self):
        """B-24: everything is collected, but only what is left is reduced."""
        self._valued_holding()
        self._operation("sell", 40000, 62, days=9)
        payment = self._payment(0, 10000, 0.1, 100000)
        self.assertRecordValues(payment, [{"cost_amount": 3600, "adjustment_amount": 120, "sale_result": 6280}])
        self.assertRecordValues(self._pool(self.broker_account), [{"quantity": 60000, "book_value": 33480}])
        self._assert_books()

    def test_foreign_currency_and_charges(self):
        for method in ("average", "fifo"):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.instrument.cost_method = method
                self._operation("buy", 100000, 60, **self._foreign(2))
                payment = self._payment(2000, 10000, 0.1, **self._foreign(3), **self._charges(50))
                # Cost 6,000 at 2; what was collected, 10,000 at 3.
                self.assertRecordValues(payment, [{
                    "cost_amount": 12000, "fx_result": 6000, "sale_result": 12000, "net_amount": 11950}])
                self.assertRecordValues(self._pool(self.broker_account), [{
                    "cost": 108000, "amount_currency": 54000, "currency_id": self.foreign.id}])
                self.assertEqual(self._position(10).amount_currency, 54000)
                self.assertEqual(self._position(9).amount_currency, 60000)
                self._assert_books()
                sale = self._operation("sell", 100000, 54, days=11, **self._foreign(3))
                self.assertRecordValues(sale, [{"fx_result": 54000, "sale_result": 0}])
                self._assert_books()
                savepoint.rollback()

    def test_cost_in_dollars(self):
        """The part paid back leaves with its own dollars."""
        dollar = self.env["investment.fx.rate"]._get_dollar()
        if self.company_a.currency_id == dollar:
            self.skipTest("The company currency is the dollar")
        self.env["investment.fx.rate"].create([{
            "company_id": self.company_a.id, "rate_type": "mep", "date": self.day + timedelta(days=days), "rate": rate,
        } for days, rate in ((0, 100), (10, 200))])
        for method in ("average", "fifo"):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.instrument.cost_method = method
                self._operation("buy", 100000, 60)
                self._payment(0, 10000, 0.1)
                self.assertEqual(self._position(10, "mep").cost_display, 540)
                savepoint.rollback()

    # ------------------------------------------------------------------
    # Only the flow of an asset module
    # ------------------------------------------------------------------
    def test_not_registered_by_hand(self):
        self._operation("buy", 100000, 60)
        draft = self._payment(2000, 0, 0, confirm=False)
        for role in ("operator", "accountant", "admin"):
            user = self.users[role]
            operation = draft.with_user(user)
            for func in (
                lambda operation=operation: operation.action_confirm(),
                lambda operation=operation: operation.write({"external_ref": "X"}),
                lambda operation=operation: operation.sudo(False).copy(),
                lambda user=user: self.env["investment.operation"].with_user(user).create({
                    "operation_type": "payment", "account_id": self.broker_account.id,
                    "instrument_id": self.instrument.id, "quantity": 1, "income_amount": 1}),
            ):
                with self.assertRaises(AccessError), self.env.cr.savepoint():
                    func()
        draft.action_confirm()
        with self.assertRaisesRegex(AccessError, "every account together"), self.env.cr.savepoint():
            draft.with_user(self.users["admin"]).action_cancel()
        sale = self._operation("sell", 1, 60, days=10, confirm=False).with_user(self.users["accountant"])
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            sale.write({"operation_type": "payment"})

    def test_wrong_values(self):
        self._operation("buy", 100000, 60)
        for income, amortization, ratio in ((-1, 10, 0.1), (10, -1, 0.1), (0, 10, 0), (10, 0, 0.1), (0, 10, 1.1), (0, 0, 0)):
            with self.subTest(values=(income, amortization, ratio)):
                with self.assertRaises(UserError), self.env.cr.savepoint():
                    self._payment(income, amortization, ratio)
        with self.assertRaisesRegex(UserError, "Only the payments"), self.env.cr.savepoint():
            self._operation("buy", 1, 60, days=1, income_amount=5)

    # ------------------------------------------------------------------
    # Measurement method
    # ------------------------------------------------------------------
    def test_measurement_fixed_by_the_first_operation(self):
        buy = self._operation("buy", 100, 100000)
        self.profile_a.measurement_method = "cost"
        other = self.env["investment.instrument"].create({
            "name": "Other", "ticker": "OTHR", "type_id": self.type_test.id})
        self._operation("buy", 100, 100000, instrument_id=other.id)
        self.assertEqual(self._pool(self.broker_account).measurement_method, "fair_value")
        self.assertEqual(self._pool(self.broker_account, other).measurement_method, "cost")
        # The charges follow the method of the holding, not the new one.
        charged = self._operation("buy", 100, 100000, days=1, **self._charges(50))
        self.assertEqual(charged.cost_amount, 100000)
        self._assert_books()
        self._set_price(110000, days=5)
        self._set_price(110000, days=5, instrument=other)
        valuation = self._valuation(5)
        self.assertEqual(valuation.line_ids.instrument_id, self.instrument)
        valuation.action_reverse()
        # Without operations there is no history to keep.
        charged.action_cancel()
        buy.action_cancel()
        self._operation("buy", 100, 100000)
        self.assertEqual(self._pool(self.broker_account).measurement_method, "cost")

    # ------------------------------------------------------------------
    # Extension points of the asset modules
    # ------------------------------------------------------------------
    def test_valuation_with_its_own_value(self):
        """The market price is still the one of the position."""
        self._operation("buy", 100000, 60)
        price = self._set_price(62, days=5)
        Valuation = self.env.registry["investment.valuation"]
        self.patch(Valuation, "_get_own_quotes", lambda valuation, pools: dict.fromkeys(pools, None))
        valuation = self.env["investment.valuation"].create({
            "company_id": self.company_a.id, "date": self.day + timedelta(days=5)})
        valuation.action_calculate()
        self.assertEqual(valuation.line_ids.issue, "price")

        quote = SimpleNamespace(
            id=None, price=61, currency_id=price.currency_id, date=price.date, source=False, instrument_id=price.instrument_id)
        self.patch(Valuation, "_get_own_quotes", lambda valuation, pools: dict.fromkeys(pools, quote))
        valuation.action_calculate()
        self.assertEqual((valuation.result, valuation.line_ids.issue), (1000, False))
        valuation.action_confirm()
        line = self._position(5)
        self.assertEqual((line.price, line.market_value, line.book_value), (62, 62000, 61000))
        self._assert_books()

    def test_valuation_with_a_pending_payment(self):
        self._operation("buy", 100000, 60)
        self._set_price(62, days=5)
        self.patch(self.env.registry["investment.valuation"], "_get_pending_pools", lambda valuation, pools: pools)
        valuation = self.env["investment.valuation"].create({
            "company_id": self.company_a.id, "date": self.day + timedelta(days=5)})
        valuation.action_calculate()
        self.assertEqual((valuation.line_ids.issue, valuation.missing_count), ("payment", 1))
        with self.assertRaisesRegex(UserError, "a payment was not registered"), self.env.cr.savepoint():
            valuation.action_confirm()
        valuation.line_ids.write({"is_excluded": True, "exclusion_reason": "Not paid yet"})
        valuation.action_confirm()
        self.assertEqual(self._pool(self.broker_account).book_value, 60000)

    def test_rejected_before_the_holding_changes(self):
        def _reject(operation, pools):
            raise UserError("Payment pending")

        self.patch(self.env.registry["investment.operation"], "_prepare_holding", _reject)
        with self.assertRaisesRegex(UserError, "Payment pending"), self.env.cr.savepoint():
            self._operation("buy", 1, 60)
        self.assertFalse(self._pool(self.broker_account).last_operation_id)

    def test_position_of_fixed_income(self):
        self._operation("buy", 100000, 60)
        line = self._position(5)
        self.assertEqual((line.maturity_date, line.accrued_interest, line.index_adjustment), (False, 0, 0))
        day = fields.Date.to_date("2030-07-09")
        self.patch(
            self.env.registry["investment.position.report"], "_get_fixed_income_values",
            lambda report, instruments, date: dict.fromkeys(instruments, {"maturity_date": day, "accrued_interest": 0.0125}))
        line = self._position(5)
        self.assertEqual((line.maturity_date, line.accrued_interest, line.index_adjustment), (day, 1250, 0))

    def test_form_opens(self):
        self._operation("buy", 100000, 60)
        payment = self._payment(2000, 10000, 0.1)
        form = Form(payment)
        self.assertEqual((form.income_amount, form.amortization_amount), (2000, 10000))
