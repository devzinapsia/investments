import base64
import io
from datetime import date

import openpyxl

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from .test_bond_collection import CollectionCommon


@tagged("post_install", "-at_install")
class TestBondOpening(CollectionCommon):
    """Bonds bought before using the module. The cut-off is March 1st, 2024."""

    def _opening(self, quantity=100000, cost=62000, bond=None, days=0, confirm=True, **vals):
        return self._operation(
            "opening", quantity, days=days, confirm=confirm, instrument_id=(bond or self.bond).id, opening_cost=cost, **vals)

    def _original(self, bond, day, **vals):
        return self._opening(bond=bond, is_original_cost=True, acquisition_date=day, **vals)

    # ------------------------------------------------------------------
    # Cost
    # ------------------------------------------------------------------
    def test_original_and_remaining_cost(self):
        for method in ("average", "fifo"):
            for scope in ("account", "company"):
                bond = self._amortizing(ticker="OC%s%s" % (method[:1], scope[:1]))
                bond.write({"cost_method": method, "cost_scope": scope})
                original = self._original(bond, date(2023, 8, 1), opening_book_value=55000)
                self.assertRecordValues(original, [{
                    "quantity": 100000, "opening_cost": 62000, "remaining_cost": 49600, "gross_amount": 49600,
                    "cost_amount": 49600, "adjustment_amount": 5400, "price": 49.6}])
                pool = self._pool(self.broker_account if scope == "account" else None, bond)
                self.assertEqual((pool.cost, pool.adjustment), (49600, 5400))
                remaining = self._opening(bond=bond, cost=49600, account_id=self.bank_account.id)
                self.assertEqual((remaining.cost_amount, remaining.is_original_cost), (49600, False))
                self._assert_books()

    def test_original_cost_in_foreign_currency(self):
        operation = self._original(self._amortizing(ticker="AMO"), date(2023, 8, 1), **self._foreign(2))
        self.assertRecordValues(operation, [{"gross_amount": 49600, "gross_company_amount": 99200, "cost_amount": 99200}])
        self.assertEqual(operation.lot_ids.amount_currency, 49600)
        self._assert_books()

    def test_bought_after_an_amortization(self):
        """Only what was amortized since the purchase: 60 left of 80."""
        bond = self._amortizing(ticker="AMO")
        operation = self._original(bond, date(2024, 2, 1), cost=50000, days=153)
        self.assertEqual((operation.trade_date, operation.cost_amount), (date(2024, 8, 1), 37500))

    def test_bought_after_the_record_date(self):
        """That payment was not for the buyer: the price did not include it."""
        bond = self._amortizing(ticker="AMO")
        bond.payment_ids.sorted("payment_date")[0].record_date = date(2023, 12, 20)
        self.assertEqual(bond._get_remaining_capital(date(2023, 12, 20), self.day), 0.8)
        self.assertEqual(bond._get_remaining_capital(date(2023, 12, 27), self.day), 1)
        self.assertEqual(self._original(bond, date(2023, 12, 27)).cost_amount, 62000)

    def test_payment_of_the_cut_off_date(self):
        """It is taken as already collected."""
        bond = self._bond([(self.day, 2, 10), (date(2025, 3, 1), 2, 90)], ticker="SAME", issue_date=date(2023, 3, 1))
        payment = bond.payment_ids.sorted("payment_date")[0]
        payment.record_date = self.day
        for account in (self.broker_account, self.bank_account):
            operation = self._original(bond, date(2023, 6, 1), account_id=account.id)
            self.assertEqual(operation.cost_amount, 55800)
        self.assertEqual(self._status(payment), "none")
        self.assertFalse(bond._get_pending_payments(self.company_a, date(2024, 12, 31)))

    def test_payment_added_after_the_opening(self):
        """The holding of the opening does not take part in it, with any method."""
        for method in ("average", "fifo"):
            bond = self._bond([(date(2025, 3, 1), 2, 90)], ticker="LATE%s" % method[:1], issue_date=date(2023, 3, 1))
            bond.write({"cost_method": method, "cost_scope": "company"})
            self._operation("buy", 100000, 50, days=-10, instrument_id=bond.id)
            self._opening(bond=bond, account_id=self.bank_account.id, acquisition_date=date(2023, 6, 1))
            payment = self.env["investment.bond.payment"].create({
                "instrument_id": bond.id, "payment_date": self.day, "record_date": self.day, "amortization_amount": 10})
            collection = self._collection(payment)
            self.assertEqual(collection.line_ids.account_id, self.broker_account)
            pool = self._pool(instrument=bond)
            # FIFO: 10% of 50,000. Average: 10% of half of 112,000.
            self.assertEqual(pool.cost, 112000 - (5000 if method == "fifo" else 5600))
            self._assert_books()

    # ------------------------------------------------------------------
    # Payment in progress: record date February 20th, paid on March 11th
    # ------------------------------------------------------------------
    def test_payment_in_progress(self):
        self.first.record_date = date(2024, 2, 20)
        for method in ("average", "fifo"):
            for scope in ("account", "company"):
                with self.subTest(method=method, scope=scope), self.env.cr.savepoint() as savepoint:
                    self.bond.write({"cost_method": method, "cost_scope": scope})
                    self._opening(60000, 37200, acquisition_date=date(2024, 1, 10))
                    self._opening(40000, 24800, acquisition_date=date(2024, 2, 20), account_id=self.bank_account.id)
                    self.assertEqual(self._status(self.first), "overdue")
                    with self.assertRaisesRegex(UserError, "was not registered"), self.env.cr.savepoint():
                        self._trade("sell", 1, 60, days=20)
                    before = self._state()
                    collection = self._collection()
                    self.assertRecordValues(collection, [{"income_amount": 2000, "amortization_amount": 10000}])
                    pools = self.env["investment.cost.pool"].search([("instrument_id", "=", self.bond.id)])
                    self.assertEqual((sum(pools.mapped("quantity")), sum(pools.mapped("cost"))), (100000, 55800))
                    self._assert_books()
                    collection.action_cancel()
                    self.assertEqual(self._state(), before)
                    self._collection()
                    self._collection(self.second)
                    self._collection(self.last)
                    self.assertEqual((sum(pools.mapped("quantity")), sum(pools.mapped("cost"))), (0, 0))
                    self._assert_books()
                    savepoint.rollback()

    def test_payment_in_progress_after_a_sale(self):
        """What was sold after the cut-off is paid too, but it has no cost."""
        self.first.record_date = date(2024, 2, 20)
        for method in ("average", "fifo"):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.bond.cost_method = method
                self._opening(acquisition_date=date(2024, 1, 10))
                self._trade("sell", 40000, 62, days=5)
                collection = self._collection()
                self.assertEqual((collection.line_ids.quantity, collection.amortization_amount), (100000, 10000))
                pool = self._pool(self.broker_account, self.bond)
                self.assertEqual((pool.quantity, pool.cost), (60000, 33480))
                self._assert_books()
                savepoint.rollback()

    def test_payment_in_progress_and_valuation(self):
        self.first.record_date = date(2024, 2, 20)
        for method in ("average", "fifo"):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.bond.cost_method = method
                self._opening(acquisition_date=date(2024, 1, 10))
                self._set_price(64, days=4, instrument=self.bond)
                valuation = self._valuation(self._day(4))
                valuation.action_confirm()
                self.assertEqual(valuation.result, 2000)
                pending = self._valuation(self._day(10))
                self.assertEqual(pending.line_ids.issue, "payment")
                pending.unlink()
                self._collection()
                pool = self._pool(self.broker_account, self.bond)
                self.assertEqual((pool.cost, pool.adjustment), (55800, 1800))
                self._assert_books()
                savepoint.rollback()

    def test_last_payment_in_progress(self):
        bond = self._bond([(date(2024, 3, 11), 2, 100)], ticker="LAST", issue_date=date(2023, 3, 1))
        bond.payment_ids.record_date = date(2024, 2, 20)
        self._opening(bond=bond, acquisition_date=date(2024, 1, 10))
        self._collection(bond.payment_ids)
        self.assertEqual(self._pool(self.broker_account, bond).quantity, 0)
        self._assert_books()

    def test_not_held_at_the_record_date(self):
        self.first.record_date = date(2024, 2, 20)
        draft = self._opening(confirm=False)
        self.assertEqual(draft.missed_payment_date, date(2024, 3, 11))
        draft.acquisition_date = date(2024, 2, 21)
        self.assertFalse(draft.missed_payment_date)
        draft.action_confirm()
        self.assertEqual(self._status(self.first), "none")
        self.assertEqual(self._status(self.second), "overdue")

    def test_cancelled_opening(self):
        self.first.record_date = date(2024, 2, 20)
        self._opening(acquisition_date=date(2024, 1, 10)).action_cancel()
        self.assertEqual(self._status(self.first), "none")

    # ------------------------------------------------------------------
    # Checks
    # ------------------------------------------------------------------
    def test_rejected(self):
        bond, day = self._amortizing(ticker="AMO"), date(2023, 8, 1)
        incomplete = self._bond([(date(2024, 1, 1), 3, 20)], ticker="INC")
        matured = self._bond([(self.day, 3, 100)], ticker="MAT")
        no_schedule = self._bond(ticker="MAT2", maturity_date=self.day)
        for message, action in (
            ("matured on", lambda: self._opening(bond=matured)),
            ("matured on", lambda: self._opening(bond=no_schedule)),
            ("is not complete", lambda: self._original(incomplete, day)),
            ("original purchase date", lambda: self._opening(bond=bond, is_original_cost=True)),
            ("exact total cost", lambda: self._operation(
                "opening", 1, 60, instrument_id=bond.id, is_original_cost=True, acquisition_date=day)),
            ("Only the opening balances", lambda: self._trade("buy", 1, 60, is_original_cost=True)),
            ("Only the opening balances", lambda: self._operation(
                "opening", 1, opening_cost=5, is_original_cost=True, acquisition_date=day)),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(UserError, message), self.env.cr.savepoint():
                action()
        # Without the original cost, the schedule is not needed.
        self.assertEqual(self._opening(bond=incomplete).cost_amount, 62000)

    def test_protected(self):
        bond = self._amortizing(ticker="AMO")
        operation = self._original(bond, date(2023, 8, 1), confirm=False)
        for role in ("reader", "operator"):
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                operation.with_user(self.users[role]).write({"is_original_cost": False})
        operation.with_user(self.users["accountant"]).action_confirm()
        with self.assertRaisesRegex(UserError, "Only draft"), self.env.cr.savepoint():
            operation.with_user(self.users["admin"]).write({"is_original_cost": False})
        self.assertEqual(operation.cost_amount, 49600)

    def test_form(self):
        bond = self._amortizing(ticker="AMO")
        records = self.env["investment.operation"].with_user(self.users["accountant"]).with_context(
            allowed_company_ids=self.company_a.ids)
        with Form(records) as form:
            form.operation_type = "opening"
            form.account_id = self.broker_account
            form.instrument_id = bond
            form.trade_date = self.day
            form.quantity = 100000
            form.opening_cost = 62000
            self.assertEqual(form.price, 62)
            form.is_original_cost = True
            form.acquisition_date = date(2023, 8, 1)
            self.assertEqual((form.price, form.remaining_cost, form.opening_residual_value), (49.6, 49600, 80))
        self.assertEqual(form.record.gross_amount, 49600)
        with Form(form.record) as form:
            form.instrument_id = self.instrument
        self.assertFalse(form.record.is_original_cost)

    # ------------------------------------------------------------------
    # Spreadsheet
    # ------------------------------------------------------------------
    def _wizard(self, rows, columns=10):
        wizard = self.env["investment.opening.import"].with_user(self.users["accountant"]).with_context(
            allowed_company_ids=self.company_a.ids).create({"date": self.day})
        wizard.action_download_template()
        book = openpyxl.load_workbook(io.BytesIO(base64.b64decode(wizard.template_file)))
        sheet = book.worksheets[0]
        self.assertEqual(sheet.max_column, 10)
        if columns < 10:
            sheet.delete_cols(10)
        for row in rows:
            sheet.append(row)
        output = io.BytesIO()
        book.save(output)
        wizard.file = base64.b64encode(output.getvalue())
        wizard.action_check()
        return wizard

    def _row(self, reference="CI-1", kind=None, day=date(2023, 8, 1), instrument="BND1", cost=62000):
        return [reference, "B-1", instrument, day, 100000, self.local.name, cost, None, None, kind]

    def test_import(self):
        self._amortizing(ticker="AMO")
        wizard = self._wizard([
            self._row("CI-1", "original", instrument="AMO"), self._row("CI-2", "Remaining", instrument="AMO"),
            self._row("CI-3", None, None, "AMO")])
        self.assertEqual((wizard.error_count, wizard.total_cost), (0, 49600 + 62000 * 2), wizard.line_ids.mapped("error"))
        self.assertEqual(wizard.line_ids.mapped("is_original_cost"), [True, False, False])
        operations = self.env["investment.operation"].search(wizard.action_import()["domain"], order="id")
        self.assertEqual(operations.mapped("cost_amount"), [49600, 62000, 62000])
        self._assert_books()

    def test_import_file_without_the_column(self):
        wizard = self._wizard([self._row()[:9]], columns=9)
        self.assertEqual((wizard.error_count, wizard.total_cost), (0, 62000))
        wizard.action_import()

    def test_import_errors(self):
        for message, row in (
            ("must be Original or Remaining", self._row(kind="other")),
            ("needs its original purchase date", self._row(kind="Original", day=None)),
            ("Only the opening balances of bonds", self._row(kind="Original", instrument="SHRD")),
        ):
            wizard = self._wizard([row])
            self.assertEqual(wizard.error_count, 1)
            self.assertIn(message, wizard.line_ids.error)
            with self.assertRaises(UserError):
                wizard.action_import()
