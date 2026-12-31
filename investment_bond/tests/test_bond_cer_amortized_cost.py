from datetime import timedelta

from odoo.exceptions import UserError
from odoo.fields import Command
from odoo.tests import tagged

from .test_bond_amortized_cost import RULES, TestBondAmortizedCost


@tagged("post_install", "-at_install")
class TestBondCerAmortizedCost(TestBondAmortizedCost):
    """Bonds adjusted by CER (design, section 6), with a base index of 100."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["investment.holiday"].search([]).unlink()
        cls.adjustment = cls.env["account.account"].with_company(cls.company_a).create({
            "name": "Test index", "code": "TIDX", "account_type": "income_other"})
        cls.profile.index_adjustment_account_id = cls.adjustment

    def _cer_bond(self, rows, **indexes):
        """:param indexes: d0=120 is the index used on ``self.day``"""
        bond = self._amortized(rows, adjustment_index="cer", index_base_value=100)
        for key, value in indexes.items():
            self._cer(bond, int(key[1:]), value)
        return bond

    def _cer(self, bond, days, value):
        day = bond._get_day_index_date(self._day(days))
        index = self.env["investment.index"].search([
            ("company_id", "=", self.company_a.id), ("index_type", "=", "cer"), ("date", "=", day)])
        if index:
            index.value = value
            return index
        return index.create({"company_id": self.company_a.id, "index_type": "cer", "date": day, "value": value})

    def _lines(self, operation):
        return (operation.accrual_amount, operation.accrual_index_amount, operation.sale_result)

    # ------------------------------------------------------------------
    # Rate, valuation and collection
    # ------------------------------------------------------------------
    def test_b_14_valuation(self):
        """80,000 real at 11.8034%: 89,442.72 a year later, times 1.5."""
        for method, scope in RULES:
            with self.subTest(method=method, scope=scope), self.env.cr.savepoint() as savepoint:
                bond = self._cer_bond([(730, 0, 100)], d0=120, d365=150, d730=200)
                self._set_rule(bond, method, scope)
                buy = self._trade(bond, "buy", 100000, 96)
                self.assertAlmostEqual(buy.effective_rate, 11.8034, 4)
                valuation = self._value(365)
                line, moves = valuation.line_ids, valuation.move_ids
                self.assertEqual((line.new_value, line.index_result, line.price_result), (134164.08, 24000, 38164.08))
                self.assertEqual(line.index_value, 150)
                self.assertAlmostEqual(line.effective_rate, 11.8034, 4)
                self.assertEqual(
                    (self._balance(self.adjustment, moves), self._balance(self.interest, moves)), (24000, 14164.08))
                self.assertEqual(self._book(bond), 134164.08)
                self._assert_books()
                # 134,164.08 at 150 are 178,885.44 at 200, and the payment is of 200,000.
                collection = self._collect(bond, 730)
                operation = collection.line_ids.operation_id
                self.assertEqual(collection.net_amount, 200000)
                self.assertEqual(self._lines(operation), (65835.92, 44721.36, 0))
                moves = operation.accrual_move_id
                self.assertEqual(
                    (self._balance(self.adjustment, moves), self._balance(self.interest, moves)), (44721.36, 21114.56))
                self.assertFalse(operation.result_move_id)
                self.assertEqual(self._book(bond), 0)
                self._assert_books()
                savepoint.rollback()

    def test_b_15_without_the_index(self):
        bond = self._cer_bond([(730, 0, 100)], d0=120)
        self._trade(bond, "buy", 100000, 96)
        # The one of other day is never used instead.
        self._cer(bond, 372, 150)
        valuation = self._value(365, confirm=False)
        self.assertEqual((valuation.line_ids.issue, valuation.line_ids.index_result), ("index", 0))
        with self.assertRaises(UserError), self.env.cr.savepoint():
            valuation.action_confirm()
        with self.assertRaisesRegex(UserError, "no CER"), self.env.cr.savepoint():
            self._trade(bond, "sell", 1000, 130, 365)
        self.assertEqual(self._book(bond), 96000)

    def test_sale_accrues_first(self):
        """The half: 67,082.04 of 134,164.08, sold for 70,000."""
        for method, scope in RULES:
            with self.subTest(method=method, scope=scope), self.env.cr.savepoint() as savepoint:
                bond = self._cer_bond([(730, 0, 100)], d0=120, d365=150)
                self._set_rule(bond, method, scope)
                self._trade(bond, "buy", 100000, 96)
                draft = self._trade(bond, "sell", 50000, 140, 365, confirm=False)
                self.assertAlmostEqual(draft.estimated_result, 2917.96, 2)
                draft.action_confirm()
                self.assertEqual(self._lines(draft), (38164.08, 24000, 2917.96))
                self._assert_books()
                savepoint.rollback()

    def test_payments_leave_no_difference(self):
        """Income and amortization, with valuations and other date for the
        index of one of the payments."""
        for method, scope in RULES:
            with self.subTest(method=method, scope=scope), self.env.cr.savepoint() as savepoint:
                bond = self._cer_bond([(365, 10, 50), (730, 5, 50)])
                self._set_rule(bond, method, scope)
                first = bond.payment_ids.sorted("payment_date")[0]
                first.index_date = self._day(200)
                for days, value in ((0, 120), (180, 133.3), (365, 151.7), (500, 160.123456), (730, 199.99)):
                    self._cer(bond, days, value)
                self._trade(bond, "buy", 60000, 98.7)
                self._trade(bond, "buy", 40001, 98.7, account_id=self.bank_account.id)
                self._value(180)
                operations = self._collect(bond, 365).line_ids.operation_id
                self.assertEqual(set(operations.mapped("sale_result")), {0})
                self.assertEqual(set(operations.ledger_ids.mapped("index_value")), {151.7})
                self._assert_books()
                self._value(500)
                operations = self._collect(bond, 730).line_ids.operation_id
                self.assertEqual(set(operations.mapped("sale_result")), {0})
                self.assertEqual(self._book(bond), 0)
                self._assert_books()
                savepoint.rollback()

    def test_payment_after_a_purchase_of_the_same_day(self):
        """The payment was added later, and its index is not the one that the
        purchase of that day has used."""
        bond = self._cer_bond([(730, 0, 100)], d0=120, d365=150)
        self._trade(bond, "buy", 100000, 96)
        # 67,082.04: the holding is worth 201,246.12.
        self.assertEqual(self._trade(bond, "buy", 50000, 134.16408, 365).accrual_amount, 38164.08)
        payment = self.env["investment.bond.payment"].create({
            "instrument_id": bond.id, "payment_date": self._day(365), "income_amount": 10, "index_date": self._day(200)})
        self._cer(bond, 365, 165)
        operation = self._collect(bond, 365).line_ids.operation_id
        self.assertEqual(payment.collection_id.net_amount, 16500)
        # A tenth more: only adjustment.
        self.assertEqual(self._lines(operation), (20124.61, 20124.61, 0))
        self.assertEqual(self._book(bond), 204870.73)
        self._assert_books()

    # ------------------------------------------------------------------
    # Corrections
    # ------------------------------------------------------------------
    def test_corrected_index(self):
        """What is booked stays: the difference goes to the next accrual."""
        bond = self._cer_bond([(730, 0, 100)], d0=120, d365=150, d730=200)
        self._trade(bond, "buy", 100000, 96)
        draft = self._value(365, confirm=False)
        self._cer(bond, 365, 151)
        with self.assertRaisesRegex(UserError, "have changed"), self.env.cr.savepoint():
            draft.action_confirm()
        self._cer(bond, 365, 150)
        draft.action_confirm()
        self._cer(bond, 0, 60)
        self._cer(bond, 365, 160)
        self.assertEqual(self._book(bond), 134164.08)
        self.assertEqual(self._lines(self._collect(bond, 730).line_ids.operation_id), (65835.92, 44721.36, 0))

    def test_corrected_base(self):
        """As a change of the schedule: the rate changes from then on, and no
        adjustment appears out of nothing."""
        bond = self._cer_bond([(730, 0, 100)], d0=120, d365=120)
        self._trade(bond, "buy", 100000, 96)
        bond.index_base_value = 96
        valuation = self._value(365, confirm=False)
        self.assertEqual(valuation.line_ids.index_result, 0)
        # 76,800 real for 100,000.
        self.assertAlmostEqual(valuation.line_ids.effective_rate, 14.1089, 4)
        bond.index_base_value = 0
        valuation.action_calculate()
        self.assertEqual(valuation.line_ids.issue, "index")

    def test_negative_adjustment(self):
        bond = self._cer_bond([(730, 0, 100)], d0=150, d365=120)
        self._trade(bond, "buy", 100000, 120)
        moves = self._value(365).move_ids
        self.assertEqual((self._balance(self.adjustment, moves), self._balance(self.interest, moves)), (-24000, 11331.26))
        self._assert_books()

    def test_without_the_account_of_the_index(self):
        self.profile.index_adjustment_account_id = False
        bond = self._cer_bond([(730, 0, 100)], d0=150, d365=120, d400=130)
        self._trade(bond, "buy", 100000, 120)
        moves = self._value(365).move_ids
        self.assertEqual((self._balance(self.expense, moves), self._balance(self.interest, moves)), (-24000, 11331.26))
        sale = self._trade(bond, "sell", 100000, 120, 400)
        self.assertEqual(self._balance(self.interest, sale.accrual_move_id), sale.accrual_amount)

    def test_undo_a_whole_life(self):
        for method, scope in RULES:
            with self.subTest(method=method, scope=scope), self.env.cr.savepoint() as savepoint:
                bond = self._cer_bond(
                    [(365, 5, 40), (730, 5, 60)], d0=120, d30=124, d90=130, d120=131, d365=150, d400=155, d730=201)
                self._set_rule(bond, method, scope)
                other = {"account_id": self.bank_account.id}
                self._check_undo([
                    lambda: self._trade(bond, "buy", 60000, 96), lambda: self._trade(bond, "buy", 40000, 101, 30, **other),
                    lambda: self._value(90),
                    lambda: self._trade(bond, "transfer", 10000, 0, 120, dest_account_id=self.bank_account.id),
                    lambda: self._collect(bond, 365), lambda: self._trade(bond, "sell", 20000, 90, 400, **other),
                    lambda: self._collect(bond, 730)])
                savepoint.rollback()

    def test_change_of_the_cost_rule(self):
        """The new holdings keep the index, so they can go on accruing."""
        for method, scope in RULES:
            with self.subTest(method=method, scope=scope), self.env.cr.savepoint() as savepoint:
                bond = self._cer_bond(
                    [(365, 10, 50), (730, 5, 50)], d0=120, d50=125, d200=140, d300=146, d365=150, d730=200)
                self._set_rule(bond, method, scope)

                def _change(bond=bond, method=method, scope=scope):
                    self.env["investment.cost.change"].create({
                        "instrument_ids": [Command.set(bond.ids)], "date": self._day(200), "reason": "Test",
                        "cost_method": "fifo" if method == "average" else "average",
                        "cost_scope": "company" if scope == "account" else "account"}).action_change()
                    change = self.env["investment.operation"].search([
                        ("operation_type", "=", "cost_change"), ("instrument_id", "=", bond.id)])
                    self.assertGreater(change.accrual_index_amount, 0)
                    self.assertEqual(set(change.ledger_ids.mapped("index_value")), {140})
                    return change

                def _collect(days, bond=bond):
                    collection = self._collect(bond, days)
                    self.assertEqual(set(collection.line_ids.operation_id.mapped("sale_result")), {0})
                    return collection

                self._check_undo([
                    lambda: self._trade(bond, "buy", 60000, 98),
                    lambda: self._trade(bond, "buy", 40000, 103, 50, account_id=self.bank_account.id),
                    _change, lambda: self._value(300), lambda: _collect(365), lambda: _collect(730)])
                savepoint.rollback()

    # ------------------------------------------------------------------
    # Warnings
    # ------------------------------------------------------------------
    def test_missing_holidays(self):
        """Without them the index of other day could be used."""
        bond = self._cer_bond([(365, 5, 50), (730, 0, 50)], d0=120, d300=140, d365=150)
        buy = self._trade(bond, "buy", 100000, 96, confirm=False)
        self.assertEqual(buy.missing_holiday_years, "2024")
        buy.action_confirm()
        self.assertFalse(buy.missing_holiday_years)
        valuation = self._value(300, confirm=False)
        self.assertEqual(valuation.missing_holiday_years, "2024")
        self.env["investment.holiday"].create({"date": self._day(3), "name": "Test"})
        self.env.invalidate_all()
        self.assertFalse(valuation.missing_holiday_years)
        # A date written by hand does not depend on them.
        sale = self._trade(bond, "sell", 1000, 96, 365, confirm=False)
        self.assertEqual(sale.missing_holiday_years, "2025")
        bond.payment_ids.sorted("payment_date")[0].index_date = self._day(350)
        self.env.invalidate_all()
        self.assertFalse(sale.missing_holiday_years)
        # Neither the other bonds, nor at fair value.
        plain = self._amortized([(365, 5, 100)], "PLN")
        self.assertFalse(self._trade(plain, "buy", 1000, 96, 365, confirm=False).missing_holiday_years)

    def test_import_without_book_value(self):
        bond = self._cer_bond([(730, 0, 100)], d0=120)
        line = {"instrument_id": bond.id, "account_id": self.broker_account.id}
        wizard = self.env["investment.opening.import"].create({
            "date": self.day, "line_ids": [Command.create({**line, "book_value": 0}), Command.create({**line, "book_value": 9})]})
        self.assertIn("AMC", wizard.missing_book_values)
        wizard.line_ids[0].book_value = 5
        self.assertFalse(wizard.missing_book_values)

    # ------------------------------------------------------------------
    # Opening balance and position
    # ------------------------------------------------------------------
    def test_opening_balance(self):
        """94,285.71 at 1.2 are 78,571.43 real: 12% with a payment of 88."""
        bond = self._cer_bond([(-10, 5, 0), (365, 0, 88), (366, 0, 12)], d0=120, d365=150)
        bond.payment_ids.filtered(lambda item: item.amortization_amount == 12).unlink()
        bond.payment_ids.filtered(lambda item: item.amortization_amount == 88).write(
            {"income_amount": 0, "amortization_amount": 100})
        opening = self._trade(
            bond, "opening", 88000, 0, confirm=False, opening_cost=50000, acquisition_date=self.day - timedelta(days=300))
        self.assertTrue(opening.is_book_value_missing)
        opening.opening_book_value = 94285.71
        self.assertFalse(opening.is_book_value_missing)
        self.assertAlmostEqual(opening.effective_rate, 12, 4)
        opening.action_confirm()
        self.assertFalse(opening.accrual_amount)
        operation = self._collect(bond, 365).line_ids.operation_id
        # 132,000 at the payment: 23,571.43 of adjustment.
        self.assertEqual(self._lines(operation), (37714.29, 23571.43, 0))
        self.assertEqual(self._book(bond), 0)
        self._assert_books()

    def test_position(self):
        bond = self._cer_bond([(730, 0, 100)], d0=120)
        self._trade(bond, "buy", 100000, 96)
        line = self._position()
        self.assertEqual((line.index_adjustment, line.has_index_adjustment), (20000, True))
        self.assertAlmostEqual(line.effective_rate, 11.8034, 4)
        line = self._position(1)
        self.assertFalse(line.has_index_adjustment)

    def test_operator(self):
        bond = self._cer_bond([(730, 0, 100)], d0=120, d365=150)
        operator = self.users["operator"]
        for kind, price, days in (("buy", 96, 0), ("sell", 140, 365)):
            operation = self._trade(bond, kind, 100000, price, days, confirm=False).with_user(operator)
            operation.action_confirm()
        self.assertEqual(self._lines(operation.sudo()), (38164.08, 24000, 5835.92))
