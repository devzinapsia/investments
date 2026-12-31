from datetime import date
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command
from odoo.tests import Form, tagged

from .common import BondCommon


@tagged("post_install", "-at_install")
class TestBond(BondCommon):
    """Cases of docs/etapa-3-bonos-diseno.md, section 13."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The foreign currency of the tests acts as the dollar.
        cls.startClassPatcher(patch.object(
            type(cls.env["investment.fx.rate"]), "_get_dollar", lambda self: cls.foreign.with_env(self.env)))

    def _fx(self, rate, days, rate_type="mep"):
        self.env["investment.fx.rate"].create({
            "company_id": self.company_a.id, "rate_type": rate_type, "rate": rate, "date": self._day(days)})

    # ------------------------------------------------------------------
    # Calculated values
    # ------------------------------------------------------------------
    def test_values_of_a_date(self):
        bond = self._amortizing()
        self.assertTrue(bond.is_schedule_complete)
        self.assertEqual(bond.maturity_date, date(2025, 1, 1))
        self.assertEqual(bond.payment_ids.mapped("residual_after"), [80, 60, 0])
        for day, expected in (
            ((2023, 6, 30), (100, None, None)),
            ((2023, 7, 1), (100, 0, 100)),
            ((2023, 12, 31), (100, 2.983333, 102.983333)),
            # The day of the payment starts a new period.
            ((2024, 1, 1), (80, 0, 80)),
            ((2024, 4, 1), (80, 1.2, 81.2)),
            ((2024, 7, 1), (60, 0, 60)),
            ((2025, 1, 1), (0, 0, 0)),
            ((2026, 1, 1), (0, 0, 0)),
        ):
            with self.subTest(day=day):
                self.assertEqual(self._values(bond, *day), expected)

    def test_amortization_between_two_incomes(self):
        """It does not cut the period of the income."""
        bond = self._bond([
            (date(2024, 7, 1), 3, 0), (date(2024, 10, 1), 0, 50), (date(2025, 1, 1), 2.4, 50),
        ], issue_date=date(2024, 1, 1))
        for day, expected in (((2024, 9, 1), (100, 0.8, 100.8)), ((2024, 10, 1), (50, 1.2, 51.2)), ((2024, 12, 1), (50, 2, 52))):
            self.assertEqual(self._values(bond, *day), expected)

    def test_day_bases(self):
        bond = self._bond([(date(2024, 8, 31), 6, 100)], issue_date=date(2024, 1, 31))
        for base, interest in (("30_360", 6 * 60 / 210), ("act_365", 6 * 60 / 213), ("act_360", 6 * 60 / 213)):
            bond.day_base = base
            # 31 January to 31 March: 60 days in both counts.
            self.assertEqual(self._values(bond, 2024, 3, 31)[1], round(interest, 6), base)

    def test_unknown_is_empty_and_not_zero(self):
        incomplete = self._bond([(date(2025, 1, 1), 3, 50)], "INC", issue_date=date(2024, 1, 1))
        self.assertFalse(incomplete.is_schedule_complete)
        self.assertEqual(self._values(incomplete, 2024, 3, 1), (None, None, None))
        no_issue = self._bond([(date(2024, 7, 1), 3, 50), (date(2025, 1, 1), 1.5, 50)], "NOI")
        self.assertEqual(self._values(no_issue, 2024, 3, 1), (100, None, None))
        self.assertEqual(self._values(no_issue, 2024, 10, 1), (50, 0.75, 50.75))
        zero_coupon = self._bond([(date(2025, 1, 1), 0, 100)], "ZERO")
        self.assertEqual(self._values(zero_coupon, 2024, 3, 1), (100, 0, 100))
        self._operation("buy", 1000, 50, instrument_id=incomplete.id)
        self._set_price(50, instrument=incomplete)
        line = self._position()
        self.assertRecordValues(line, [{
            "has_residual_value": False, "has_accrued_interest": False, "has_parity": False, "has_index_adjustment": False,
            "maturity_date": date(2025, 1, 1), "market_value": 500}])

    def test_form_today(self):
        today = fields.Date.context_today(self.env.user)
        bond = self._bond([(fields.Date.add(today, days=1), 0, 100)], issue_date=today)
        self.env["investment.price"].create({"listing_id": bond.listing_ids.id, "date": today, "price": 80})
        bond.invalidate_recordset()
        self.assertRecordValues(bond, [{
            "residual_value": 100, "accrued_interest": 0, "technical_value": 100, "parity": 80,
            "has_residual_value": True, "has_technical_value": True, "has_parity": True}])
        bond.payment_ids.amortization_amount = 90
        self.assertRecordValues(bond, [{
            "has_residual_value": False, "has_technical_value": False, "has_parity": False}])

    # ------------------------------------------------------------------
    # Operations
    # ------------------------------------------------------------------
    def test_b_01_uat_05_purchase(self):
        bond = self._bond()
        self.assertEqual(bond.price_base, 100)
        operation = self._operation("buy", 10000, 80, instrument_id=bond.id)
        self.assertEqual((operation.gross_amount, operation.asset_move_id.amount_total), (8000, 8000))
        self.assertRecordValues(self._pool(self.broker_account, bond), [
            {"quantity": 10000, "cost": 8000, "measurement_method": "fair_value"}])
        self._assert_books()

    def test_b_02_market_value_without_the_residual(self):
        bond = self._amortizing()
        self._operation("buy", 10000, 80, instrument_id=bond.id)
        # 30 March 2024 + 2 days: 90 of the 180 days of the period.
        days = (date(2024, 4, 1) - self.day).days
        self._set_price(60, days, bond)
        line = self._position(days)
        self.assertRecordValues(line, [{
            "market_value": 6000, "residual_value": 80, "accrued_interest": 120, "parity": 73.89,
            "has_residual_value": True, "has_accrued_interest": True, "has_parity": True, "has_index_adjustment": False,
            "maturity_date": date(2025, 1, 1)}])
        valuation = self.env["investment.valuation"].create({"date": self._day(days)})
        valuation.action_calculate()
        valuation.action_confirm()
        self.assertEqual(valuation.line_ids.mapped("price_result"), [-2000])
        self._assert_books()
        sale = self._operation("sell", 4000, 65, days + 1, instrument_id=bond.id)
        self.assertEqual(sale.sale_result, 200)
        self._assert_books()
        valuation_2 = self._pool(self.broker_account, bond)
        self.assertEqual((valuation_2.quantity, valuation_2.book_value), (6000, 3600))

    def test_transfer(self):
        bond = self._bond()
        self._operation("buy", 10000, 80, instrument_id=bond.id)
        self._operation("transfer", 4000, days=1, instrument_id=bond.id, dest_account_id=self.bank_account.id)
        self.assertEqual(self._pool(self.bank_account, bond).cost, 3200)
        self._assert_books()

    def test_b_16_dollar_of_the_bond(self):
        dollar = self.foreign
        self.env["res.currency.rate"].create({
            "currency_id": dollar.id, "company_id": self.company_a.id, "name": self._day(1), "inverse_company_rate": 1100})
        self._fx(1200, 1)
        for number, (name, result) in enumerate((("mep", 8000000), ("official", 1500000))):
            with self.subTest(dollar=name):
                bond = self._bond([(date(2025, 1, 1), 0, 100)], "B16%s" % number, currency_id=dollar.id)
                bond.with_company(self.company_a).dollar = name
                self._operation("buy", 100000, 70000, instrument_id=bond.id)
                sale = self._operation("sell", 100000, 65, 1, instrument_id=bond.id, currency_id=dollar.id)
                self.assertEqual((sale.gross_amount, sale.sale_result), (65000, result))
        self._assert_books()

    def test_parity_with_other_currency(self):
        """Issued in dollars and quoted in pesos: the price is converted with
        the dollar of the bond, and without its rate there is no parity."""
        dollar = self.foreign
        bond = self._bond([(date(2025, 1, 1), 0, 100)], currency_id=dollar.id, listing_ids=[
            Command.create({"code": "BND1", "currency_id": self.local.id})])
        bond.with_company(self.company_a).dollar = "mep"
        self._operation("buy", 10000, 70000, instrument_id=bond.id)
        self._set_price(72000, instrument=bond)
        line = self._position()
        self.assertEqual((line.market_value, line.has_parity), (7200000, False))
        self._fx(1200, 0)
        line = self._position()
        self.assertEqual((line.market_value, line.has_parity), (7200000, True))
        self.assertAlmostEqual(line.parity, 60, 6)
        self.assertAlmostEqual(self._position(currency="mep").parity, 60, 6)

    def test_only_at_fair_value(self):
        bond = self._bond()
        for method in ("cost", "amortized_cost"):
            self.profile_a.measurement_method = method
            for kind, vals in (("buy", {}), ("opening", {})):
                operation = self._operation(kind, 100, 80, confirm=False, instrument_id=bond.id, **vals)
                with self.assertRaisesRegex(UserError, "fair value"), self.env.cr.savepoint():
                    operation.action_confirm()
        self.assertFalse(self._pool(self.broker_account, bond))
        self.profile_a.measurement_method = "fair_value"
        self._operation("opening", 100, 80, instrument_id=bond.id)
        # Fixed by the first operation: the change of the profile does not reach it.
        self.profile_a.measurement_method = "cost"
        self._operation("sell", 50, 80, 1, instrument_id=bond.id)
        self._operation("buy", 100, 80, instrument_id=self.instrument.id)

    def test_no_splits_nor_dividends(self):
        bond = self._bond()
        self._operation("buy", 100, 80, instrument_id=bond.id)
        split = self._operation(
            "split", 0, days=1, confirm=False, instrument_id=bond.id, account_id=False, ratio_new=2)
        dividend = self._operation("dividend", 100, 1, 1, confirm=False, instrument_id=bond.id)
        for operation in (split, dividend):
            with self.assertRaisesRegex(UserError, "no splits nor dividends"), self.env.cr.savepoint():
                operation.action_confirm()

    # ------------------------------------------------------------------
    # Type of the instrument
    # ------------------------------------------------------------------
    def test_price_base_is_always_100(self):
        bond = self._bond()
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            bond.price_base = 1
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.type_bond.price_base = 1
        with Form(self.env["investment.instrument.type"]) as form:
            form.name, form.code, form.behavior = "Other bond", "OTHER_BOND", "bond"
            self.assertEqual(form.price_base, 100)
        with Form(self.env["investment.instrument"]) as form:
            form.name = "By hand"
            form.type_id = self.type_bond
            self.assertEqual(form.price_base, 100)

    def test_change_of_type_in_the_form(self):
        self.assertEqual(self.instrument.price_base, 1)
        with Form(self.instrument) as form:
            form.type_id = self.type_bond
        self.assertEqual((self.instrument.type_behavior, self.instrument.price_base), ("bond", 100))

    def test_change_of_type(self):
        bond, stock = self._bond(), self.instrument
        stock.write({"type_id": self.type_bond.id, "price_base": 100})
        stock.write({"type_id": self.type_test.id, "price_base": 1})
        self._operation("buy", 100, 80, instrument_id=bond.id)
        self._operation("buy", 100, 80)
        with self.assertRaisesRegex(UserError, "with operations"), self.env.cr.savepoint():
            bond.type_id = self.type_test
        with self.assertRaisesRegex(UserError, "with operations"), self.env.cr.savepoint():
            stock.write({"type_id": self.type_bond.id, "price_base": 100})
        bond.type_id = self.env.ref("investment_bond.instrument_type_corporate")
        for kind, behavior in ((self.type_test, "bond"), (bond.type_id, "quantity")):
            with self.assertRaisesRegex(UserError, "type with instruments"), self.env.cr.savepoint():
                kind.behavior = behavior
        with_schedule = self._amortizing(ticker="SCH")
        with self.assertRaisesRegex(ValidationError, "Only bonds"), self.env.cr.savepoint():
            with_schedule.type_id = self.type_test

    def test_filters(self):
        held, other = self._amortizing(), self._bond(ticker="BND2")
        self._operation("buy", 100, 80, instrument_id=held.id)
        self.env.flush_all()
        self.env.invalidate_all()
        Instrument = self.env["investment.instrument"].with_context(allowed_company_ids=self.company_a.ids)
        both = [("id", "in", (held | other).ids)]
        self.assertEqual(Instrument.search([*both, ("has_holding", "=", True)]), held)
        self.assertEqual(Instrument.search([*both, ("has_holding", "=", False)]), other)
        self.assertEqual(Instrument.search([*both, ("has_holding", "!=", True)]), other)
        self.assertEqual((held.has_holding, other.has_holding), (True, False))
        self.assertEqual(Instrument.search([*both, ("is_schedule_complete", "=", False)]), other)
        self.assertEqual(Instrument.search([*both, ("maturity_date", "<", "today")]), held)
        soon = self._bond(ticker="SOON", maturity_date=fields.Date.add(fields.Date.today(), months=12))
        late = self._bond(ticker="LATE", maturity_date=fields.Date.add(fields.Date.today(), months=13))
        self.assertEqual(Instrument.search([
            ("id", "in", (soon | late | held).ids), ("maturity_date", ">=", "today"),
            ("maturity_date", "<=", "today +12m")]), soon)
        self._operation("sell", 100, 80, 1, instrument_id=held.id)
        self.assertFalse(Instrument.search([*both, ("has_holding", "=", True)]))
        self.assertEqual(self.env["investment.position.report"].search_count([("type_id.behavior", "=", "bond")]), 0)
