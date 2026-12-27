import base64
import io
from datetime import timedelta

import openpyxl

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from .common import TermDepositCommon


@tagged("post_install", "-at_install")
class TestTermDepositOpening(TermDepositCommon):
    """Term deposits already in force: docs/etapa-3-diseno.md, section 6."""

    def _check_local(self, deposit, without_entry):
        operation = deposit.purchase_operation_id
        self.assertEqual((operation.operation_type, operation.state), ("opening", "confirmed"))
        self.assertEqual((operation.cost_amount, operation.adjustment_amount), (1000000, 10000))
        self.assertEqual(operation.lot_ids.date, self.day)
        self.assertFalse(operation.asset_move_id)
        self.assertEqual(self._balance(operation.result_move_id, self.asset_account), 0 if without_entry else 1010000)
        self.assertFalse(self._balance(operation.result_move_id, self.income_account))
        self.assertFalse(deposit.can_register_payment)
        self.assertTrue(deposit.is_opening)
        self._assert_books()
        self.assertEqual(self._value(20).price_result, 10000)
        sale = self._collect(deposit)
        self.assertEqual((sale.asset_move_id.amount_total, sale.sale_result), (1030000, 10000))
        self.assertEqual(self._pool(self.broker_account, deposit.instrument_id).book_value, 0)
        self._assert_books()

    def test_e3_16_opening(self):
        deposit = self._deposit(constitute=False)
        with Form(self.env["investment.term.deposit.opening"].with_context(default_deposit_id=deposit.id)) as form:
            form.date = self.day + timedelta(days=10)
            self.assertEqual((form.interest, form.book_value), (10000, 1010000))
        form.record.action_load()
        self._check_local(deposit, False)

    def test_e3_20_without_entry(self):
        deposit = self._deposit(constitute=False)
        self._opening(deposit, 10, load=True, without_entry=True)
        self.assertFalse(deposit.purchase_operation_id.move_ids)
        self._check_local(deposit, True)

    def test_e3_17_foreign_currency(self):
        self._set_rate(1100, 10)
        self._set_rate(1150, 30)
        deposit = self._deposit(10000, 3.65, currency_id=self.foreign.id, constitute=False)
        wizard = self._opening(deposit, 10)
        self.assertEqual((wizard.interest, wizard.rate, wizard.book_value), (10, 1100, 11011000))
        wizard.action_load()
        pool = self._pool(self.broker_account, deposit.instrument_id)
        self.assertEqual((pool.book_value, pool.adjustment_currency, pool.is_adjustment_mixed), (11011000, 10, False))
        line = deposit.purchase_operation_id.result_move_id.line_ids.filtered(lambda line: line.balance > 0)
        self.assertEqual((line.currency_id, line.amount_currency), (self.foreign, 10010))
        self._assert_books()
        sale = self._collect(deposit)
        self.assertEqual((sale.sale_result, sale.fx_result), (23000, 500500))
        self._assert_books()

    def test_any_cost_rule_and_cancellation(self):
        for method, scope in (("fifo", "account"), ("average", "company"), ("fifo", "company")):
            self.company_a.write({"investment_cost_method": method, "investment_cost_scope": scope})
            deposit = self._deposit(constitute=False)
            self._opening(deposit, 10, load=True)
            valuation = self._value(20)
            self.assertEqual(valuation.price_result, 10000)
            self._assert_books()
            self.assertEqual(self._collect(deposit).sale_result, 10000)
            self._assert_books()
            deposit.action_cancel_collection()
            valuation.action_reverse()
            deposit.action_cancel()
            self.assertEqual(deposit.state, "cancelled")
            self._assert_books()

    def test_values_of_the_accounting(self):
        self._set_rate(1100, 10)
        deposit = self._deposit(10000, 3.65, currency_id=self.foreign.id, constitute=False)
        self._opening(deposit, 10, load=True, interest=9.5, rate=1090)
        self.assertEqual(self._pool(self.broker_account, deposit.instrument_id).book_value, 10910355)
        self._assert_books()

    def test_impossible_values(self):
        deposit = self._deposit(constitute=False)
        for days, vals in ((-1, {}), (100000, {}), (10, {"interest": -1}), (10, {"interest": 30000.01})):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                self._opening(deposit, days, load=True, **vals)
        self.env["res.currency.rate"].search([("currency_id", "=", self.foreign.id)]).unlink()
        foreign = self._deposit(100, currency_id=self.foreign.id, constitute=False)
        with self.assertRaisesRegex(UserError, "official rate"):
            self._opening(foreign, 10, load=True)
        self._opening(deposit, 10, load=True)
        with self.assertRaises(UserError):
            self._opening(deposit, 10, load=True)

    def test_matured_before_the_cutoff(self):
        deposit = self._deposit(constitute=False)
        self._opening(deposit, 40, load=True)
        self.assertEqual((deposit.opening_interest, deposit.state), (30000, "matured"))
        self.assertGreater(deposit._get_default_collection_date(), deposit.maturity_date)
        sale = self._collect(deposit, self.day + timedelta(days=41))
        self.assertEqual(sale.sale_result, 0)
        self._assert_books()

    def test_position(self):
        deposit = self._deposit(constitute=False)
        self._opening(deposit, 10, load=True)
        line = self._position(10)
        self.assertEqual((line.cost, line.book_value, line.market_value, line.accrued_interest), (1000000, 1010000, 1010000, 10000))
        self.assertIn(deposit, deposit.search([("is_opening", "=", True)]))
        self.assertNotIn(deposit, deposit.search([("is_opening", "=", False)]))

    # ------------------------------------------------------------------
    # Import
    # ------------------------------------------------------------------
    def _wizard(self, rows, days=10, **vals):
        Import = self.env["investment.term.deposit.import"].with_user(self.users["accountant"]).with_context(
            allowed_company_ids=self.company_a.ids)
        wizard = Import.create({"date": self.day + timedelta(days=days), **vals})
        wizard.action_download_template()
        book = openpyxl.load_workbook(io.BytesIO(base64.b64decode(wizard.template_file)))
        for row in rows:
            book.worksheets[0].append(row)
        output = io.BytesIO()
        book.save(output)
        wizard.file = base64.b64encode(output.getvalue())
        return wizard

    def _row(self, certificate="C1", account="B-1", currency=None, capital=1000000, start=0, maturity=30, rate=36.5,
             interest=None, opening=None, exchange=None, kind=None, index=None, adjustment=None):
        return [certificate, account, currency or self.local.name, capital, self.day + timedelta(days=start),
                self.day + timedelta(days=maturity), rate, interest, opening, exchange, kind, index, adjustment]

    def test_import(self):
        self._set_rate(1100, 10)
        rows = [self._row(), self._row("C2", currency=self.foreign.name, capital=10000, rate=3.65),
                self._row("C3", interest=30000.05, opening=9999.99)]
        wizard = self._wizard(rows)
        wizard.action_check()
        self.assertEqual((wizard.row_count, wizard.error_count), (3, 0), wizard.line_ids.mapped("error"))
        self.assertAlmostEqual(wizard.total_book_value, 1010000 + 11011000 + 1009999.99, 2)
        self.assertFalse(self.env["investment.term.deposit"].search_count([("certificate", "in", ("C1", "C2", "C3"))]))
        action = wizard.action_import()
        deposits = self.env["investment.term.deposit"].search(action["domain"], order="certificate")
        self.assertEqual(deposits.mapped("opening_interest"), [10000, 10, 9999.99])
        self.assertEqual(deposits.mapped("interest"), [30000, 30, 30000.05])
        self.assertEqual(deposits.mapped("maturity_date"), [self.day + timedelta(days=30)] * 3)
        self._assert_books()
        again = self._wizard(rows)
        again.action_check()
        self.assertEqual(again.error_count, 3)
        with self.assertRaises(UserError):
            again.action_import()

    def test_import_uva(self):
        for days, value in ((0, 1000), (30, 1020)):
            self.env["investment.index"].create({"index_type": "uva", "date": self.day + timedelta(days=days), "value": value})
        rows = [
            self._row("U1", maturity=73, rate=1, kind="uva"),
            self._row("U2", start=-400, maturity=73, rate=1, kind="UVA", index=500, adjustment=1040000, opening=5),
            self._row("U3", maturity=73, kind="Traditional"),
        ]
        wizard = self._wizard(rows, days=30)
        wizard.action_check()
        self.assertFalse(wizard.error_count, wizard.line_ids.mapped("error"))
        deposits = self.env["investment.term.deposit"].search(wizard.action_import()["domain"], order="certificate")
        self.assertEqual(deposits.mapped("opening_adjustment"), [20000, 1040000, 0])
        self.assertEqual(deposits.mapped("opening_interest")[:2], [838.36, 5])
        self.assertEqual(deposits.mapped("start_index"), [1000, 500, 0])
        self._assert_books()
        rows = [
            self._row("X1", kind="other"), self._row("X2", kind="uva", interest=5), self._row("X3", index=5),
            self._row("X4", kind="uva", currency=self.foreign.name), self._row("X5", kind="uva", start=1, maturity=60),
        ]
        wizard = self._wizard(rows, days=30)
        wizard.action_check()
        self.assertEqual(wizard.error_count, 5)
        # Without the UVA of the cut-off date.
        wizard = self._wizard([
            self._row("X6", kind="uva", maturity=60), self._row("X7", kind="uva", maturity=60, adjustment=20500)], days=31)
        wizard.action_check()
        self.assertEqual(wizard.error_count, 2)

    def test_import_errors(self):
        self.env["res.currency.rate"].search([("currency_id", "=", self.foreign.id)]).unlink()
        bank = self.bank_account.number
        rows = [
            self._row(), self._row(), self._row("E1", account="NONE"), self._row("E2", currency="ZZZ"),
            self._row("E3", maturity=0), self._row("E4", start=11, maturity=40), self._row("E5", opening=30001),
            self._row("E6", currency=self.foreign.name), self._row("E7", exchange=5), self._row("E8", capital=-1),
            self._row("E9", account=bank, currency=self.foreign.name), self._row(None),
        ]
        wizard = self._wizard(rows)
        wizard.action_check()
        self.assertEqual(sorted(wizard.line_ids.mapped("row")), list(range(3, 14)))
        with self.assertRaises(UserError):
            wizard.action_import()

    def test_import_needs_accountant(self):
        wizard = self._wizard([self._row()])
        with self.assertRaises(AccessError):
            wizard.with_user(self.users["operator"]).action_import()

    def test_base_template_mentions_it(self):
        lines, _tables = self.env["investment.opening.import"]._get_guide()
        self.assertTrue(any("in force" in line for line in lines))
