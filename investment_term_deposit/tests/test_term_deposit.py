from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command
from odoo.tests import Form, tagged

from .common import TermDepositCommon


@tagged("post_install", "-at_install")
class TestTermDeposit(TermDepositCommon):
    """Acceptance cases of docs/etapa-3-diseno.md, section 6."""

    def test_e3_06_accrued_interest(self):
        deposit = self._deposit()
        self.assertEqual(deposit.interest, 30000)
        self.assertEqual(deposit.maturity_amount, 1030000)
        self.assertEqual(deposit.maturity_date, self.day + timedelta(days=30))
        accrued = [deposit._get_accrued_interest(self.day + timedelta(days=days)) for days in (-5, 0, 10, 30, 45)]
        self.assertEqual(accrued, [0, 0, 10000, 30000, 30000])
        operation = deposit.purchase_operation_id
        self.assertEqual((operation.state, operation.cost_amount), ("confirmed", 1000000))
        bill = operation.asset_move_id
        self.assertEqual((bill.move_type, bill.state, bill.amount_total, bill.partner_id), (
            "in_invoice", "posted", 1000000, self.broker))
        self.assertEqual(self._balance(bill, self.asset_account), 1000000)
        self.assertEqual(self._balance(bill, self.payable_account), -1000000)
        self._assert_books()

    def test_e3_07_valued_and_collected(self):
        deposit = self._deposit()
        valuation = self._value(10)
        self.assertEqual((valuation.price_result, valuation.fx_result), (10000, 0))
        self.assertEqual(self._balance(valuation.move_ids, self.income_account), -10000)
        self.assertEqual(self._pool(self.broker_account, deposit.instrument_id).book_value, 1010000)
        self._assert_books()
        operation = self._collect(deposit)
        self.assertEqual(deposit.state, "collected")
        self.assertEqual(deposit.collection_date, self.day + timedelta(days=30))
        credit = operation.asset_move_id
        self.assertEqual((credit.move_type, credit.amount_total), ("in_refund", 1030000))
        self.assertEqual(operation.sale_result, 20000)
        self.assertEqual(self._balance(operation.result_move_id, self.income_account), -20000)
        self.assertEqual(self._pool(self.broker_account, deposit.instrument_id).book_value, 0)
        self._assert_books()

    def test_e3_10_two_equal_deposits(self):
        deposits = self._deposit() | self._deposit()
        self.assertEqual(len(deposits.instrument_id), 2)
        self._value(10)
        lines = self._position(10)
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines.mapped("quantity"), [1, 1])
        self.assertEqual(lines.mapped("cost"), [1000000, 1000000])
        self._collect(deposits[0])
        self.assertEqual(self._position().instrument_id, deposits[1].instrument_id)
        self._assert_books()

    def _foreign_deposit(self):
        for days, rate in ((0, 1000), (10, 1100), (30, 1150)):
            self._set_rate(rate, days)
        return self._deposit(10000, 3.65, currency_id=self.foreign.id)

    def test_e3_11_foreign_currency(self):
        deposit = self._foreign_deposit()
        self.assertEqual(deposit.interest, 30)
        self.assertEqual(deposit.purchase_operation_id.cost_amount, 10000000)
        valuation = self._value(10)
        self.assertEqual((valuation.price_result, valuation.fx_result), (11000, 1000000))
        self.assertEqual(self._pool(self.broker_account, deposit.instrument_id).adjustment_currency, 10)
        self._assert_books()

    def test_e3_12_foreign_currency_collected(self):
        deposit = self._foreign_deposit()
        self._value(10)
        operation = self._collect(deposit)
        self.assertEqual(operation.asset_move_id.currency_id, self.foreign)
        self.assertEqual(operation.asset_move_id.amount_total, 10030)
        self.assertEqual((operation.sale_result, operation.fx_result), (23000, 500500))
        self.assertEqual(self._pool(self.broker_account, deposit.instrument_id).book_value, 0)
        self._assert_books()

    def _pay(self, deposit, journal=None):
        action = deposit.action_register_payment()
        wizard = Form.from_action(self.env, action).save()
        proposed = wizard.journal_id
        if journal:
            wizard.journal_id = journal
        wizard.action_create_payments()
        return proposed

    def test_e3_13_journal_of_each_currency(self):
        third = self.env.ref("base.GBP")
        third.active = True
        bank_third = self.env["account.journal"].create({
            "name": "Test bank third", "type": "bank", "code": "TB3", "currency_id": third.id,
            "company_id": self.company_a.id})
        self.broker_account.journal_line_ids = [
            Command.create({"currency_id": third.id, "journal_id": bank_third.id})]
        self._set_rate(1000)
        self._set_rate(1300, currency=third)
        journals = self.bank_local | self.bank_foreign | bank_third
        # With an outstanding account the payment settles the bill at once.
        outstanding = self.env["account.account"].create({
            "name": "Test outstanding payments", "code": "TOUT1", "account_type": "asset_current", "reconcile": True,
            "company_ids": [Command.set(self.company_a.ids)]})
        (journals.inbound_payment_method_line_ids | journals.outbound_payment_method_line_ids).payment_account_id = outstanding
        for currency, journal in ((self.local, self.bank_local), (self.foreign, self.bank_foreign), (third, bank_third)):
            deposit = self._deposit(5000, currency_id=currency.id)
            self.assertEqual(deposit.journal_id, journal)
            wrong = self.bank_foreign if currency != self.foreign else self.bank_local
            with self.assertRaisesRegex(UserError, currency.name), self.env.cr.savepoint():
                self._pay(deposit, wrong)
            self.assertEqual(self._pay(deposit), journal)
            self.assertEqual(deposit.purchase_operation_id.state, "settled")
            self._collect(deposit)
            self.assertEqual(self._pay(deposit), journal)
            self.assertEqual(deposit.sale_operation_id.state, "settled")
            self.assertFalse(deposit.can_register_payment)
        self._assert_books()

    def test_payment_without_outstanding_account(self):
        """The payment has no entry: the operation is settled when the bank
        statement is reconciled, not before."""
        self._patch_enterprise_payments()
        journal = self.bank_foreign
        self._set_rate(1000)
        deposit = self._deposit(5000, currency_id=self.foreign.id)
        self._pay(deposit)
        operation = deposit.purchase_operation_id
        bill = operation._get_current_moves().filtered(lambda move: move.move_type == "in_invoice")
        self.assertEqual(operation.state, "confirmed")
        self.assertFalse(deposit.can_register_payment)
        with self.assertRaises(UserError):
            deposit.action_register_payment()
        with self.assertRaisesRegex(UserError, "Cancel the payment"), self.env.cr.savepoint():
            deposit.action_cancel()
        payable = bill.line_ids.filtered(lambda line: line.account_id.account_type == "liability_payable")
        entry = self.env["account.move"].create({
            "journal_id": self.env["account.journal"].search(
                [("type", "=", "general"), ("company_id", "=", self.company_a.id)], limit=1).id,
            "date": bill.date,
            "line_ids": [
                Command.create({"account_id": payable.account_id.id, "partner_id": payable.partner_id.id,
                                "currency_id": self.foreign.id, "amount_currency": -payable.amount_currency,
                                "balance": -payable.balance}),
                Command.create({"account_id": journal.default_account_id.id, "currency_id": self.foreign.id,
                                "amount_currency": payable.amount_currency, "balance": payable.balance}),
            ],
        })
        entry.action_post()
        (payable | entry.line_ids.filtered(lambda line: line.account_id == payable.account_id)).reconcile()
        self.assertEqual(operation.state, "settled")
        self._assert_books()

    def test_e3_14_currency_without_journal(self):
        third = self.env.ref("base.GBP")
        third.active = True
        self._set_rate(1300, currency=third)
        journals = self.env["account.journal"].search_count([])
        deposit = self._deposit(constitute=False, currency_id=third.id)
        self.assertFalse(deposit.journal_id)
        with self.assertRaisesRegex(UserError, "GBP"), self.env.cr.savepoint():
            deposit.action_constitute()
        self.env.invalidate_all()
        self.assertEqual((deposit.state, deposit.instrument_id.id), ("draft", False))
        self.assertEqual(self.env["account.journal"].search_count([]), journals)

    def test_e3_15_always_the_official_dollar(self):
        dollar = self.env.ref("base.USD")
        if self.local != dollar:
            dollar.active = True
            if dollar != self.foreign:
                bank = self.env["account.journal"].create({
                    "name": "Test bank dollars", "type": "bank", "code": "TBU", "currency_id": dollar.id,
                    "company_id": self.company_a.id})
                self.broker_account.journal_line_ids = [
                    Command.create({"currency_id": dollar.id, "journal_id": bank.id})]
            self._set_rate(1000, currency=dollar)
            self.env["investment.fx.rate"].create([
                {"company_id": self.company_a.id, "rate_type": kind, "date": self.day, "rate": 1400}
                for kind in ("mep", "ccl")])
            operation = self._deposit(100, currency_id=dollar.id).purchase_operation_id
            self.assertEqual((operation.rate, operation.dollar), (1000, "official"))
        with self.assertRaises(ValidationError):
            self.deposit_type.allows_dollar = True

    def test_missing_official_rate(self):
        self.env["res.currency.rate"].search([("currency_id", "=", self.foreign.id)]).unlink()
        with self.assertRaisesRegex(UserError, "official rate"):
            self._deposit(100, currency_id=self.foreign.id)

    # ------------------------------------------------------------------
    # Accounts, dates and rounding
    # ------------------------------------------------------------------
    def test_interest_never_goes_to_the_result_accounts(self):
        """Neither as a holding gain nor as a sale gain, with any measurement."""
        other = self.income_account.copy({"code": "TINV8", "name": "Other gains"})
        for method in ("fair_value", "amortized_cost", "cost"):
            self.profile_a.write({
                "measurement_method": method, "holding_gain_account_id": other.id, "sale_gain_account_id": other.id})
            deposit = self._deposit()
            valuation = self._value(10)
            operation = self._collect(deposit)
            moves = valuation.move_ids | operation.result_move_id
            self.assertEqual(self._balance(moves, self.income_account), -30000)
            self.assertFalse(self._balance(moves, other))
            self._assert_books()
            operation.action_cancel()
            valuation.action_reverse()
            deposit.action_cancel()

    def test_collected_after_a_valuation_past_the_maturity(self):
        deposit = self._deposit()
        self.assertEqual(self._value(45).price_result, 30000)
        self.assertEqual(deposit._get_default_collection_date(), fields.Date.context_today(deposit))
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self._collect(deposit, self.day + timedelta(days=30))
        operation = self._collect(deposit, self.day + timedelta(days=46))
        self.assertEqual(operation.sale_result, 0)
        self.assertFalse(operation.result_move_id)
        self._assert_books()

    def test_not_collected_before_the_maturity(self):
        deposit = self._deposit()
        with self.assertRaisesRegex(UserError, "matures on"):
            self._collect(deposit, self.day + timedelta(days=29))

    def test_edited_interest_closes_to_the_cent(self):
        deposit = self._deposit(1234567.89, 33.33, constitute=False, term_days=37)
        deposit.interest = 41711.03
        deposit.action_constitute()
        self.assertEqual(deposit.maturity_amount, 1276278.92)
        results = [self._value(days).price_result for days in (7, 19, 31)]
        operation = self._collect(deposit)
        self.assertAlmostEqual(sum(results) + operation.sale_result, 41711.03, 2)
        self.assertEqual(operation.asset_move_id.amount_total, 1276278.92)
        self._assert_books()

    def test_any_cost_rule(self):
        for method, scope in (("fifo", "account"), ("average", "company"), ("fifo", "company")):
            self.company_a.write({"investment_cost_method": method, "investment_cost_scope": scope})
            deposit = self._deposit()
            self._value(10)
            self.assertEqual(self._collect(deposit).sale_result, 20000)
            self._assert_books()
            deposit.sale_operation_id.action_cancel()
            self.env["investment.valuation"].search([
                ("state", "=", "confirmed"), ("company_id", "=", self.company_a.id)]).action_reverse()
            deposit.action_cancel()
            self._assert_books()

    def test_withholdings(self):
        """In the bill of the charges, as any charge of a sale."""
        deposit = self._deposit()
        self.charge_product.supplier_taxes_id = False
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self._collect(deposit, lines=[{"product_id": self.charge_product.id, "amount": 0}])
        operation = self._collect(deposit, lines=[{"product_id": self.charge_product.id, "amount": 1500}])
        self.assertEqual(operation.charge_move_id.amount_total, 1500)
        self.assertEqual(operation.total_amount, 1028500)
        self._assert_books()

    def test_draft_posting_mode(self):
        self.company_a.investment_posting_mode = "draft"
        deposit = self._deposit()
        self.assertEqual(deposit.purchase_operation_id.asset_move_id.state, "draft")
        self._collect(deposit)
        self._assert_books()
        deposit.action_cancel_collection()
        deposit.action_cancel()
        self._assert_books()

    # ------------------------------------------------------------------
    # Position
    # ------------------------------------------------------------------
    def test_position(self):
        self._operation("buy", 10, 100)
        self._set_price(120, 10)
        self._set_rate(1000)
        deposit = self._deposit()
        foreign = self._deposit(100, currency_id=self.foreign.id)
        lines = {line.instrument_id: line for line in self._position(1)}
        self.assertFalse(lines[self.instrument].maturity_date)
        self._set_rate(1100, 10)
        lines = {line.instrument_id: line for line in self._position(10)}
        line = lines[deposit.instrument_id]
        self.assertEqual((line.market_value, line.gain, line.accrued_interest), (1010000, 10000, 10000))
        self.assertEqual(line.maturity_date, deposit.maturity_date)
        self.assertEqual(line.type_id, self.deposit_type)
        line = lines[foreign.instrument_id]
        self.assertEqual((line.market_value, line.accrued_interest, line.amount_currency), (111100, 1, 100))
        self.assertTrue(all(item.has_portfolio_percent for item in lines.values()))
        self.assertAlmostEqual(sum(item.portfolio_percent for item in lines.values()), 100, 2)
        report = self.env["investment.position.report"]
        self.assertEqual(report._get_missing_message(self.day + timedelta(days=10), "company"), "")
        grouped = report.with_context(investment_position_date="2024-03-11")._read_group(
            [("maturity_date", "!=", False), ("company_id", "=", self.company_a.id)], ["maturity_date:month"], ["book_value:sum"])
        self.assertEqual(grouped, [(fields.Date.to_date("2024-03-01"), 1100000)])

    def test_position_today_without_prices(self):
        """A deposit never asks for a price, nor uses one loaded by mistake."""
        deposit = self._deposit()
        self.env["investment.price"].create({
            "listing_id": deposit.instrument_id.listing_ids.id, "date": fields.Date.today(), "price": 5})
        line = self._position()
        self.assertEqual((line.market_value, line.has_market_value), (1030000, True))
        self.assertEqual(
            self.env["investment.position.report"]._get_missing_message(fields.Date.today(), "company"), "")
        self.assertFalse(deposit.instrument_id.current_price_id)
