from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, tagged

from .common import TermDepositCommon


@tagged("post_install", "-at_install")
class TestTermDepositUva(TermDepositCommon):
    """Term deposits in UVA: docs/etapa-3-diseno.md, section 6."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.uva_account = cls.income_account.copy({"code": "TUVA1", "name": "UVA adjustment"})
        cls.profile_a.index_adjustment_account_id = cls.uva_account
        for days, value in ((0, 1000), (30, 1020), (73, 1050)):
            cls._set_index(value, days)

    @classmethod
    def _set_index(cls, value, days):
        return cls.env["investment.index"].create({
            "index_type": "uva", "date": cls.day + timedelta(days=days), "value": value})

    @classmethod
    def _uva(cls, **vals):
        return cls._deposit(**{"rate": 1, "deposit_type": "uva", "term_days": 73, **vals})

    def _assert_results(self, moves, adjustment, interest):
        self.assertAlmostEqual(-self._balance(moves, self.uva_account), adjustment, 2)
        self.assertAlmostEqual(-self._balance(moves, self.income_account), interest, 2)

    def test_e3_08_uva(self):
        deposit = self._uva()
        self.assertEqual(deposit.start_index, 1000)
        self.assertEqual(deposit._get_amounts(self.day), (0, 0))
        self.assertEqual(deposit._get_amounts(self.day + timedelta(days=73)), (50000, 2100))
        self.assertEqual(deposit._get_amounts(self.day + timedelta(days=100)), (50000, 2100))
        sale = self._collect(deposit)
        self.assertEqual(sale.asset_move_id.amount_total, 1052100)
        self.assertEqual((deposit.settled_adjustment, deposit.settled_interest), (50000, 2100))
        self._assert_results(sale.result_move_id, 50000, 2100)
        self.assertEqual(self._pool(self.broker_account, deposit.instrument_id).book_value, 0)
        self._assert_books()

    def test_valued_and_collected(self):
        for method, scope in (("average", "account"), ("fifo", "account"), ("fifo", "company")):
            self.company_a.write({"investment_cost_method": method, "investment_cost_scope": scope})
            deposit = self._uva()
            valuation = self._value(30)
            self.assertEqual((valuation.price_result, valuation.line_ids.index_result), (20838.36, 20000))
            self._assert_results(valuation.move_ids, 20000, 838.36)
            self._assert_books()
            sale = self._collect(deposit)
            self._assert_results(sale.result_move_id, 30000, 1261.64)
            self._assert_books()
            deposit.action_cancel_collection()
            self.assertEqual((deposit.settled_adjustment, deposit.settled_interest), (0, 0))
            valuation.action_reverse()
            # The adjustment of a reversed valuation is not booked any more.
            sale = self._collect(deposit)
            self._assert_results(sale.result_move_id, 50000, 2100)
            deposit.action_cancel_collection()
            deposit.action_cancel()
            self._assert_books()

    def test_due_date_of_a_collected_one(self):
        """The detail adds up to what was collected, not to the projection."""
        deposit = self._uva()
        self.assertIn("plus the UVA adjustment", deposit._prepare_due_date()["title"])
        self._collect(deposit)
        item = deposit._prepare_due_date()
        self.assertIn("1,052,100.00", item["title"])
        self.assertEqual(
            [line.replace("\N{NO-BREAK SPACE}", " ").split(" ")[-1].strip("$") for line in item["lines"]],
            ["1,000,000.00", "50,000.00", "2,100.00"])

    def test_two_valuations_and_past_the_maturity(self):
        deposit = self._uva()
        self._value(30)
        valuation = self._value(80)
        self._assert_results(valuation.move_ids, 30000, 1261.64)
        sale = self._collect(deposit, self.day + timedelta(days=81))
        self.assertFalse(sale.result_move_id)
        self._assert_books()

    def test_e3_19_opening(self):
        deposit = self._uva(constitute=False)
        with Form(self.env["investment.term.deposit.opening"].with_context(default_deposit_id=deposit.id)) as form:
            form.date = self.day + timedelta(days=30)
            self.assertEqual((form.adjustment, form.interest, form.book_value), (20000, 838.36, 1020838.36))
        form.record.action_load()
        self.assertEqual(self._pool(self.broker_account, deposit.instrument_id).book_value, 1020838.36)
        self._assert_books()
        self._set_index(1030, 45)
        self._assert_results(self._value(45).move_ids, 10000, 431.50)
        self._assert_results(self._collect(deposit).result_move_id, 20000, 830.14)
        self._assert_books()

    def test_opening_with_an_old_index(self):
        """Its UVA may be before the ones loaded."""
        deposit = self._uva(constitute=False, days=-400, term_days=473)
        self.assertEqual(deposit.start_index, 0)
        with self.assertRaisesRegex(UserError, "constitution date"), self.env.cr.savepoint():
            self._opening(deposit, 30, load=True)
        deposit.start_index = 500
        self._opening(deposit, 30, load=True)
        self.assertEqual(deposit.opening_adjustment, 1040000)
        self._assert_books()

    def test_without_own_account(self):
        self.profile_a.index_adjustment_account_id = False
        deposit = self._uva()
        self.assertEqual(self._balance(self._value(30).move_ids, self.income_account), -20838.36)
        self.assertAlmostEqual(self._balance(self._collect(deposit).result_move_id, self.income_account), -31261.64, 2)
        self._assert_books()

    def test_index_that_goes_down(self):
        self._set_index(990, 40)
        self._uva()
        self._value(30)
        self._assert_results(self._value(40).move_ids, -30000, 246.57)
        self._assert_books()

    def test_missing_index(self):
        """The value of another day is never used instead."""
        self.env["investment.index"].search([("value", "=", 1050)]).unlink()
        deposit = self._uva()
        self.assertTrue(deposit.is_index_missing)
        valuation = self.env["investment.valuation"].create({"date": self.day + timedelta(days=31)})
        valuation.action_calculate()
        self.assertEqual((valuation.line_ids.issue, valuation.line_ids.index_result), ("price", 0))
        with self.assertRaises(UserError):
            valuation.action_confirm()
        self.assertFalse(self._position(31).has_market_value)
        with self.assertRaisesRegex(UserError, "There is no UVA"), self.env.cr.savepoint():
            self._collect(deposit)
        wizard = self.env["investment.term.deposit.collect"].create({"deposit_id": deposit.id})
        self.assertTrue(wizard.is_index_missing)
        # Both amounts: an empty interest is not a deposit without interest.
        wizard.adjustment = 49999.99
        with self.assertRaisesRegex(UserError, "There is no UVA"), self.env.cr.savepoint():
            wizard.action_collect()
        other = self._uva(constitute=False)
        with self.assertRaisesRegex(UserError, "There is no UVA"), self.env.cr.savepoint():
            self._opening(other, 31, load=True, adjustment=20500)
        wizard.write({"adjustment": 49999.99, "interest": 2100.01})
        self.assertEqual(wizard.maturity_amount, 1052100)
        wizard.action_collect()
        self._assert_results(deposit.sale_operation_id.result_move_id, 49999.99, 2100.01)
        self._assert_books()

    def test_index_loaded_after_the_draft(self):
        deposit = self._uva(constitute=False, days=5)
        with self.assertRaisesRegex(UserError, "constitution date"), self.env.cr.savepoint():
            deposit.action_constitute()
        self._set_index(1003, 5)
        deposit.with_user(self.users["operator"]).action_constitute()
        self.assertEqual(deposit.start_index, 1003)
        self._assert_books()

    def test_the_index_of_the_constitution_is_kept(self):
        deposit = self._uva()
        self.env["investment.index"].search([("value", "=", 1000)]).value = 900
        self.assertEqual(deposit._get_amounts(self.day + timedelta(days=30))[0], 20000)
        with self.assertRaises(UserError):
            deposit.start_index = 1

    def test_only_in_company_currency(self):
        with self.assertRaises(ValidationError):
            self._uva(constitute=False, currency_id=self.foreign.id)
        with Form(self.env["investment.term.deposit"]) as form:
            form.account_id = self.broker_account
            form.start_date = self.day
            form.currency_id = self.foreign
            form.deposit_type = "uva"
            self.assertEqual((form.currency_id, form.start_index), (self.local, 1000))
            form.capital = 1000

    def test_traditional_cannot_be_changed_at_collection(self):
        """Neither adjustment nor another interest, even if the browser sends them."""
        deposit = self._deposit()
        wizard = self.env["investment.term.deposit.collect"].create({"deposit_id": deposit.id})
        wizard.write({"adjustment": 5, "interest": 1})
        wizard.action_collect()
        self.assertEqual((deposit.settled_adjustment, deposit.settled_interest), (0, 30000))
        other = self._deposit(constitute=False)
        with self.assertRaises(UserError):
            self._opening(other, 10, load=True, adjustment=5)

    def test_impossible_amounts(self):
        deposit = self._uva()
        for vals in ({"interest": -1}, {"adjustment": -1000000}):
            wizard = self.env["investment.term.deposit.collect"].create({"deposit_id": deposit.id})
            wizard.write(vals)
            with self.assertRaises(UserError), self.env.cr.savepoint():
                wizard.action_collect()
        self._assert_books()

    # ------------------------------------------------------------------
    # Early cancellation
    # ------------------------------------------------------------------
    def _early(self, deposit, days, **vals):
        wizard = self.env["investment.term.deposit.collect"].with_user(self.users["accountant"]).create({
            "deposit_id": deposit.id, "is_early": True, "date": self.day + timedelta(days=days), **vals})
        wizard.action_collect()
        return deposit.sale_operation_id

    def test_e3_22_early_cancellation(self):
        """What was accrued goes back: only the early interest is left."""
        for own_account in (True, False):
            self.profile_a.index_adjustment_account_id = self.uva_account if own_account else False
            for rate, interest in ((5, 5479.45), (0.1, 109.59), (0, 0)):
                deposit = self._uva(early_rate=rate)
                valuation = self._value(30)
                self._assert_books()
                sale = self._early(deposit, 40)
                self.assertEqual((deposit.state, deposit.is_early), ("collected", True))
                self.assertFalse(self.company_a._get_investment_due_dates(self.day, deposit.maturity_date))
                self.assertEqual((deposit.settled_adjustment, deposit.settled_interest), (0, interest))
                self.assertAlmostEqual(sale.asset_move_id.amount_total, 1000000 + interest, 2)
                moves = valuation.move_ids | sale.result_move_id
                self.assertFalse(self._balance(moves, self.profile_a.interest_expense_account_id))
                self._assert_results(moves, 0, interest)
                if own_account:
                    self._assert_results(sale.result_move_id, -20000, interest - 838.36)
                self.assertEqual(self._pool(self.broker_account, deposit.instrument_id).book_value, 0)
                self._assert_books()
                deposit.action_cancel_collection()
                self.assertEqual((deposit.is_early, deposit.settled_interest), (False, 0))
                valuation.action_reverse()
                deposit.action_cancel()
                self._assert_books()

    def test_early_cancellation_without_valuation(self):
        """It needs no index, and the rate and the amount can be corrected."""
        deposit = self._uva()
        sale = self._early(deposit, 35, early_rate=5, interest=4794.5, line_ids=[])
        self._assert_results(sale.result_move_id, 0, 4794.5)
        self.assertEqual(deposit.early_rate, 5)
        with self.assertRaises(UserError):
            deposit.early_rate = 6
        self._assert_books()

    def test_early_cancellation_of_an_opening(self):
        deposit = self._uva(constitute=False)
        self._opening(deposit, 30, load=True)
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self._early(deposit, 29, early_rate=5)
        sale = self._early(deposit, 40, early_rate=5)
        self._assert_results(sale.result_move_id, -20000, 5479.45 - 838.36)
        self._assert_books()

    def test_early_cancellation_refused(self):
        deposit = self._uva(early_rate=5)
        for days, vals in ((0, {}), (73, {}), (40, {"interest": -1}), (40, {"early_rate": -1, "interest": 0})):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                self._early(deposit, days, **vals)
        with self.assertRaisesRegex(UserError, "UVA"), self.env.cr.savepoint():
            self._early(self._deposit(), 10)
        self._set_index(1030, 45)
        self._value(45)
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self._early(deposit, 40)
        self._collect(deposit)
        with self.assertRaises(UserError):
            self._early(deposit, 50)
        self._assert_books()

    def test_early_cancellation_registered_late(self):
        """The deposit has already matured, but the bank cancelled it before."""
        deposit = self._uva(early_rate=5)
        self.assertEqual(deposit.state, "matured")
        self.assertTrue(self._uva(days=5, start_index=1000).is_index_missing)
        with Form(self.env["investment.term.deposit.collect"].with_context(
                default_deposit_id=deposit.id, default_is_early=True)) as form:
            self.assertEqual(form.date, self.day + timedelta(days=72))
            form.date = self.day + timedelta(days=40)
        form.record.action_collect()
        self.assertEqual(deposit.settled_interest, 5479.45)
        self._assert_books()

    def test_collected_does_not_follow_the_index(self):
        deposit = self._uva(early_rate=5)
        self._early(deposit, 40)
        self.env["investment.index"].search([("value", "=", 1050)]).unlink()
        self.env.invalidate_all()
        self.assertEqual((deposit.accrued_adjustment, deposit.accrued_interest, deposit.is_index_missing), (0, 5479.45, False))
        other = self._deposit()
        self._collect(other)
        self.assertEqual((other.accrued_adjustment, other.accrued_interest, other.is_index_missing), (0, 30000, False))

    def test_early_cancellation_form(self):
        today = fields.Date.context_today(self.env.user)
        self._set_index(1100, (today - self.day).days - 40)
        deposit = self._uva(start_date=today - timedelta(days=40), early_rate=5)
        with Form(self.env["investment.term.deposit.collect"].with_context(
                default_deposit_id=deposit.id, default_is_early=True)) as form:
            self.assertEqual((form.date, form.interest, form.maturity_amount), (today, 5479.45, 1005479.45))
            form.early_rate = 10
            self.assertEqual(form.interest, 10958.9)

    def test_position(self):
        deposit = self._uva()
        other = self._deposit()
        lines = {line.instrument_id: line for line in self._position(30)}
        line = lines[deposit.instrument_id]
        self.assertAlmostEqual(line.market_value, 1020838.36, 2)
        self.assertAlmostEqual(line.index_adjustment, 20000, 2)
        self.assertAlmostEqual(line.accrued_interest, 838.36, 2)
        self.assertEqual((lines[other.instrument_id].index_adjustment, lines[other.instrument_id].accrued_interest), (0, 30000))
        # Once collected, still in the position of a previous date.
        self._collect(deposit)
        self.assertNotIn(deposit.instrument_id, self._position().instrument_id)
        line = self._position(30).filtered(lambda item: item.instrument_id == deposit.instrument_id)
        self.assertAlmostEqual(line.index_adjustment, 20000, 2)
