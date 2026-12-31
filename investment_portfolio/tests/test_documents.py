from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Command
from odoo.tests import Form, tagged

from .common import InvestmentCommon


@tagged("post_install", "-at_install")
class TestDocuments(InvestmentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()
        cls.env.user.group_ids += cls.env.ref("analytic.group_analytic_accounting")
        plan = cls.env["account.analytic.plan"].create({"name": "Test plan"})
        cls.analytic_1, cls.analytic_2, model_account = cls.env["account.analytic.account"].create([
            {"name": name, "plan_id": plan.id, "company_id": cls.company_a.id} for name in ("One", "Two", "Model")])
        cls.plan = plan
        # Hostile setup: nothing of this may reach the documents.
        cls.env["account.analytic.distribution.model"].create({
            "partner_id": cls.broker.id, "analytic_distribution": {str(model_account.id): 100},
            "company_id": cls.company_a.id,
        })
        position = cls.env["account.fiscal.position"].create({
            "name": "Test position", "company_id": cls.company_a.id,
            "account_ids": [Command.create({
                "account_src_id": cls.asset_account.id, "account_dest_id": cls.company_data["default_account_expense"].id,
            })],
        })
        cls.broker.with_company(cls.company_a).write({
            "property_account_position_id": position.id,
            "property_supplier_payment_term_id": cls.env.ref("account.account_payment_term_30days").id,
        })
        cls.env["res.currency.rate"].search([("currency_id", "=", cls.foreign.id)]).unlink()
        cls.env["res.currency.rate"].create({
            "currency_id": cls.foreign.id, "company_id": cls.company_a.id, "name": "2020-01-01", "rate": 0.5,
        })

    def _balances(self):
        self.env.flush_all()
        groups = self.env["account.move.line"]._read_group(
            [("company_id", "=", self.company_a.id), ("parent_state", "!=", "cancel")],
            ["account_id"], ["balance:sum"])
        return {account: round(balance, 2) for account, balance in groups if round(balance, 2)}

    def _pay(self, moves, amount, currency=None):
        """Bank transaction reconciled with the documents, with core code only."""
        st_line = self.env["account.bank.statement.line"].create({
            "journal_id": self.company_data["default_journal_bank"].id, "amount": amount, "date": self.day,
            "payment_ref": "Test", "partner_id": self.broker.id,
        })
        suspense = st_line._seek_for_lines()[1]
        suspense.account_id = self.payable_account
        lines = moves.line_ids.filtered(lambda line: line.account_id == self.payable_account)
        (suspense | lines).reconcile()
        return suspense

    # ------------------------------------------------------------------
    # Acceptance cases
    # ------------------------------------------------------------------
    def test_e1_01_purchase(self):
        buy = self._operation("buy", 100, 1000, external_ref="B-1", **self._charges(500))
        self.assertRecordValues(buy, [{
            "tax_amount": 105, "total_amount": 100605, "state": "confirmed", "result_move_id": False,
            "asset_account_id": self.asset_account.id,
        }])
        self.assertRecordValues(buy.asset_move_id, [{
            "move_type": "in_invoice", "state": "posted", "partner_id": self.broker.id, "date": self.day,
            "invoice_date": self.day, "invoice_date_due": self.day, "journal_id": self.profile_a.asset_journal_id.id,
            "amount_total": 100000, "amount_tax": 0, "fiscal_position_id": False, "investment_role": "asset",
        }])
        self.assertRecordValues(buy.asset_move_id.line_ids.sorted("balance"), [
            {"account_id": self.payable_account.id, "balance": -100000, "quantity": 0, "analytic_distribution": False},
            {"account_id": self.asset_account.id, "balance": 100000, "quantity": 100, "analytic_distribution": False},
        ])
        self.assertRecordValues(buy.charge_move_id, [{
            "move_type": "in_invoice", "state": "posted", "amount_untaxed": 500, "amount_tax": 105, "amount_total": 605,
            "date": self.day, "journal_id": self.profile_a.charges_journal_id.id,
        }])
        self.assertEqual(self._balances()[self.payable_account], -100605)
        self.assertEqual(self._balances()[self.company_data["default_account_expense"]], 500)
        self._assert_books()

    def test_e1_02_sale(self):
        self._operation("buy", 100, 1000, **self._charges(500))
        before = self._balances()
        sale = self._operation("sell", 40, 1150, days=1, **self._charges(230))
        self.assertRecordValues(sale, [{"tax_amount": 48.3, "total_amount": 45721.7, "sale_result": 6000}])
        self.assertRecordValues(sale.asset_move_id, [{"move_type": "in_refund", "amount_total": 46000}])
        self.assertAlmostEqual(sale.charge_move_id.amount_total, 278.3)
        after = self._balances()
        self.assertAlmostEqual(after[self.payable_account] - before[self.payable_account], 45721.7)
        self.assertEqual(after[self.asset_account], 60000)
        self.assertEqual(after[self.company_data["default_account_revenue"]], -6000)
        self._assert_books()

    def test_e1_10_cancel_restores_the_accounts(self):
        for foreign in (False, True):
            for mode in ("auto", "draft"):
                with self.subTest(foreign=foreign, mode=mode):
                    self.company_a.investment_posting_mode = mode
                    vals = {"instrument_id": self.instrument.copy().id}
                    states, operations = [], []
                    for day, (operation_type, quantity, price, rate) in enumerate((
                        ("opening", 3, 33.33, 1000), ("buy", 7, 41.17, 1033.333333), ("sell", 5, 50.01, 1200.5),
                        ("sell", 5, 20, 1300),
                    )):
                        states.append(self._balances())
                        charges = self._charges(5.55) if operation_type != "opening" else {}
                        operations.append(self._operation(
                            operation_type, quantity, price, days=day, **vals, **charges,
                            **(self._foreign(rate) if foreign else {})))
                        self._assert_books()
                    for operation, state in zip(reversed(operations), reversed(states)):
                        documents = operation.move_ids
                        operation.action_cancel()
                        self.assertEqual(self._balances(), state)
                        self._assert_books()
                        self.assertEqual(operation.state, "cancelled")
                        reversals = operation.move_ids - documents
                        if mode == "draft":
                            self.assertEqual(set(documents.mapped("state")), {"cancel"})
                            self.assertFalse(reversals)
                        else:
                            self.assertEqual(len(reversals), len(documents))
                            self.assertEqual(set(operation.move_ids.mapped("state")), {"posted"})
                            self.assertEqual(set(reversals.mapped("date")), {operation.trade_date})

    def _purchase_journal(self, code):
        journal = self.env["account.journal"].create({
            "name": "Charges %s" % code, "type": "purchase", "code": code, "company_id": self.company_a.id})
        if "l10n_latam_use_documents" in journal._fields:
            journal.l10n_latam_use_documents = False
        return journal

    def test_charges_journal(self):
        """The one of the account, of the profile and of the settings, in that order."""
        by_account, by_settings = self._purchase_journal("TCHA"), self._purchase_journal("TCHS")
        self.company_a.investment_charges_journal_id = by_settings
        profile_journal = self.profile_a.charges_journal_id
        self.assertEqual(self._operation("buy", 1, 10, **self._charges(5)).charge_move_id.journal_id, profile_journal)
        self.broker_account.charges_journal_id = by_account
        buy = self._operation("buy", 1, 10, **self._charges(5))
        self.assertRecordValues(buy.charge_move_id, [{"journal_id": by_account.id, "state": "posted"}])
        self.broker_account.charges_journal_id = self.profile_a.charges_journal_id = False
        self.assertEqual(self._operation("buy", 1, 10, **self._charges(5)).charge_move_id.journal_id, by_settings)
        self.company_a.investment_charges_journal_id = False
        with self.assertRaisesRegex(UserError, "no journal for the charges"):
            self._operation("buy", 1, 10, **self._charges(5))

    def _withholding(self, account, amount):
        product = self._new_service(account, is_investment_withholding=True)
        self.profile_a.charge_product_ids += product
        return Command.create({"product_id": product.id, "amount": amount})

    def test_collect_net_of_withholdings(self):
        self._operation("buy", 100, 1000)
        dividend = self._operation(
            "dividend", 100, 10, days=1, charge_ids=[self._withholding(self.asset_account.copy({"code": "TWH1"}), 100)])
        moves = dividend.asset_move_id | dividend.withholding_move_id
        self._pay(moves, 900)
        self.assertEqual(dividend.state, "settled")
        self.assertEqual(moves.mapped("amount_residual"), [0, 0])
        with self.assertRaisesRegex(UserError, "is reconciled"):
            dividend.action_cancel()
        moves.line_ids.remove_move_reconcile()
        dividend.action_cancel()
        self._assert_books()

    def test_opening_account_of_the_settings(self):
        own, default = self.profile_a.opening_account_id, self.asset_account.copy({"code": "TOPN1"})
        self.company_a.investment_opening_account_id = default
        self.assertIn(own, self._operation("opening", 1, 10).result_move_id.line_ids.account_id)
        self.profile_a.opening_account_id = False
        opening = self._operation("opening", 1, 10)
        self.assertEqual(opening.result_move_id.line_ids.account_id, self.asset_account | default)
        self._assert_books()

    def test_document_settings(self):
        admin = self.users["admin"]
        journal, account = self._purchase_journal("TCHS"), self.asset_account.copy({"code": "TOPN2"})
        self.env["investment.settings"].with_user(admin).create({
            "charges_journal_id": journal.id, "withholding_journal_id": journal.id, "opening_account_id": account.id,
        }).execute()
        self.assertRecordValues(self.company_a, [{
            "investment_charges_journal_id": journal.id, "investment_withholding_journal_id": journal.id,
            "investment_opening_account_id": account.id}])
        wrong = self.profile_a.misc_journal_id
        for record, name, value in (
            (self.company_a, "investment_charges_journal_id", wrong),
            (self.company_a, "investment_withholding_journal_id", wrong),
            (self.company_a, "investment_charges_journal_id", self.profile_b.charges_journal_id),
            (self.company_a, "investment_opening_account_id", self.asset_accounts[self.company_b]),
            (self.broker_account, "charges_journal_id", wrong),
            (self.broker_account, "charges_journal_id", self.profile_b.charges_journal_id),
        ):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                record[name] = value
        with self.assertRaises(AccessError):
            self.broker_account.with_user(self.users["operator"]).charges_journal_id = journal

    def test_e1_14_reconcile_the_payment(self):
        buy = self._operation("buy", 100, 1000, **self._charges(500))
        line = self._pay(buy.asset_move_id | buy.charge_move_id, -100605)
        self.assertEqual(buy.state, "settled")
        self.assertFalse(buy.asset_move_id.amount_residual or buy.charge_move_id.amount_residual)
        with self.assertRaisesRegex(UserError, "is reconciled"):
            buy.action_cancel()
        line.remove_move_reconcile()
        self.assertEqual(buy.state, "confirmed")
        buy.action_cancel()
        self._assert_books()

    def test_e1_14_only_one_document_paid(self):
        buy = self._operation("buy", 100, 1000, **self._charges(500))
        self._pay(buy.asset_move_id, -100000)
        self.assertEqual(buy.state, "confirmed")
        with self.assertRaisesRegex(UserError, "is reconciled"):
            buy.action_cancel()

    def test_e1_14_enterprise_reconciliation(self):
        StLine = self.env["account.bank.statement.line"]
        if not hasattr(StLine, "set_line_bank_statement_line"):
            self.skipTest("account_accountant is not installed")
        buy = self._operation("buy", 100, 1000, **self._charges(500))
        st_line = StLine.create({
            "journal_id": self.company_data["default_journal_bank"].id, "amount": -100605, "date": self.day,
            "payment_ref": "Test", "partner_id": self.broker.id,
        })
        lines = (buy.asset_move_id | buy.charge_move_id).line_ids.filtered(
            lambda line: line.account_id == self.payable_account)
        accountant = st_line.with_user(self.users["accountant"]).with_context(allowed_company_ids=self.company_a.ids)
        accountant.set_line_bank_statement_line(lines.ids)
        self.assertTrue(st_line.is_reconciled)
        self.assertEqual(buy.state, "settled")
        accountant.action_unreconcile_entry()
        self.assertEqual(buy.state, "confirmed")

    def test_e1_15_standard_transfer(self):
        transfer = self.company_a.transfer_account_id
        model = self.env["account.reconcile.model"].search([
            ("company_id", "=", self.company_a.id), ("line_ids.account_id", "=", transfer.id)], limit=1)
        self.assertTrue(model)
        broker_journal = self.company_data["default_journal_bank"].copy({"name": "Broker", "code": "TBRK"})
        lines = self.env["account.bank.statement.line"]
        for journal, amount in ((self.company_data["default_journal_bank"], -150000), (broker_journal, 150000)):
            st_line = self.env["account.bank.statement.line"].create({
                "journal_id": journal.id, "amount": amount, "date": self.day, "payment_ref": "Transfer"})
            if hasattr(model, "trigger_reconciliation_model"):
                # The button of the bank reconciliation (Enterprise).
                model.trigger_reconciliation_model(st_line.ids)
                self.assertEqual(st_line.line_ids.reconcile_model_id, model)
            else:
                # Without it, only the entry that the model would leave.
                st_line._seek_for_lines()[1].account_id = model.line_ids.account_id
            lines |= st_line
        balances = self._balances()
        self.assertFalse(balances.get(transfer))
        self.assertEqual(balances[self.company_data["default_journal_bank"].default_account_id], -150000)
        self.assertEqual(balances[broker_journal.default_account_id], 150000)

    def test_e1_16_draft_documents(self):
        self.company_a.investment_posting_mode = "draft"
        self._operation("buy", 100, 1000, **self._charges(500))
        sale = self._operation("sell", 40, 1150, days=1, **self._charges(230))
        documents = sale.asset_move_id | sale.charge_move_id | sale.result_move_id
        self.assertEqual(set(documents.mapped("state")), {"draft"})
        self.assertTrue(sale.has_draft_documents)
        self.assertFalse(sale.is_charge_number_pending or sale.can_register_payment)
        self._assert_books()
        before = self._balances()
        accountant = documents.with_user(self.users["accountant"]).with_context(allowed_company_ids=self.company_a.ids)
        accountant.with_context(validate_analytic=True).action_post()
        self.assertEqual(set(documents.mapped("state")), {"posted"})
        self.assertEqual(set(documents.mapped("date")), {sale.trade_date})
        self.assertEqual(self._balances(), before)
        self.assertFalse(sale.has_draft_documents)
        self._assert_books()

    def test_e1_18_loss_without_optional_accounts(self):
        self._operation("buy", 10, 100)
        sale = self._operation("sell", 10, 80, days=1)
        self.assertRecordValues(sale.result_move_id.line_ids.sorted("balance"), [
            {"account_id": self.asset_account.id, "balance": -200},
            {"account_id": self.profile_a.interest_expense_account_id.id, "balance": 200},
        ])
        self._assert_books()

    # ------------------------------------------------------------------
    # Amounts
    # ------------------------------------------------------------------
    def test_results_in_their_own_accounts(self):
        """A loss of the price and a gain of the exchange rate do not net."""
        Account = self.env["account.account"]
        accounts = Account.create([
            {"name": name, "code": "TRES%s" % index, "account_type": "income"}
            for index, name in enumerate(("Sale gain", "Sale loss", "FX gain", "FX loss"))])
        self.profile_a.write({
            "sale_gain_account_id": accounts[0].id, "sale_loss_account_id": accounts[1].id,
            "exchange_gain_account_id": accounts[2].id, "exchange_loss_account_id": accounts[3].id,
        })
        self._operation("buy", 10, 100, **self._foreign(1000))
        sale = self._operation("sell", 10, 90, days=1, **self._foreign(1200))
        self.assertRecordValues(sale, [{"sale_result": -120000, "fx_result": 200000}])
        self.assertRecordValues(sale.result_move_id.line_ids.sorted("balance"), [
            {"account_id": accounts[2].id, "balance": -200000},
            {"account_id": self.asset_account.id, "balance": 80000},
            {"account_id": accounts[1].id, "balance": 120000},
        ])
        self._assert_books()

    def test_opposite_results_of_the_same_amount(self):
        self._operation("buy", 10, 100, **self._foreign(1000))
        sale = self._operation("sell", 10, 80, days=1, **self._foreign(1250))
        self.assertRecordValues(sale, [{"sale_result": -250000, "fx_result": 250000}])
        self.assertEqual(len(sale.result_move_id.line_ids), 2)
        self._assert_books()

    def test_sale_at_cost_has_no_entry(self):
        self._operation("buy", 10, 100)
        self.assertFalse(self._operation("sell", 10, 100).result_move_id)
        self._assert_books()

    def test_foreign_amounts_to_the_cent(self):
        """Prices and quantities that Odoo would round in another way."""
        for quantity, price, rate, base in (
            (3, 33.333333, 1033.333333, 1), (3, 1.111111, 1000, 1), (0.123456, 987.654321, 1234.567891, 1),
            (1234.567, 0.123456, 1417.5, 1), (10000, 80.125, 1099.99, 100), (7, 12.345, 999.995, 1),
        ):
            with self.subTest(quantity=quantity, price=price, rate=rate):
                instrument = self.instrument.copy()
                instrument.price_base = base
                buy = self._operation("buy", quantity, price, instrument_id=instrument.id, **self._foreign(rate))
                self.assertAlmostEqual(buy.asset_move_id.amount_total, buy.gross_amount, 2)
                line = buy.asset_move_id.line_ids.filtered(lambda line: line.account_id == self.asset_account)
                self.assertAlmostEqual(line.balance, buy.gross_company_amount, 2)
                self.assertAlmostEqual(line.amount_currency, buy.gross_amount, 2)
                self._assert_books()

    def test_charges_in_the_cost(self):
        self.profile_a.measurement_method = "cost"
        buy = self._operation("buy", 10, 100, **self._foreign(1000), **self._charges(5))
        self.assertEqual(buy.cost_amount, 1005000)
        line = buy.charge_move_id.invoice_line_ids
        self.assertRecordValues(line, [{
            "account_id": self.asset_account.id, "balance": 5000, "analytic_distribution": False}])
        self._assert_books()
        self._operation("sell", 10, 110, days=1, **self._foreign(1100), **self._charges(7))
        self._assert_books()

    def test_charges_billed_apart(self):
        self.broker_account.charges_mode = "external"
        buy = self._operation("buy", 10, 100, **self._charges(5))
        self.assertFalse(buy.charge_move_id)
        self._pay(buy.asset_move_id, -1000)
        self.assertEqual(buy.state, "settled")

    def test_opening(self):
        opening = self._operation("opening", 10, 100, **self._foreign(1000))
        self.assertRecordValues(opening.result_move_id.line_ids.sorted("balance"), [
            {"account_id": self.profile_a.opening_account_id.id, "balance": -1000000, "amount_currency": -1000},
            {"account_id": self.asset_account.id, "balance": 1000000, "amount_currency": 1000},
        ])
        self.assertEqual(opening.state, "confirmed")
        without = self._operation("opening", 10, 100, opening_without_entry=True)
        self.assertFalse(without.move_ids)
        self._assert_books()
        without.action_cancel()
        self.profile_a.opening_account_id = False
        with self.assertRaisesRegex(UserError, "no counterpart"):
            self._operation("opening", 10, 100)

    def test_transfer_has_no_documents(self):
        self._operation("buy", 10, 100)
        transfer = self._operation("transfer", 4, days=1, dest_account_id=self.bank_account.id)
        self.assertFalse(transfer.move_ids)
        self.assertEqual(self._pool(self.bank_account).asset_account_id, self.asset_account)
        self._assert_books()

    def test_account_is_fixed_by_the_first_operation(self):
        self._operation("buy", 10, 100)
        other = self.asset_account.copy({"code": "TINV9", "name": "Other"})
        self.asset_products[self.company_a].with_company(self.company_a).property_account_expense_id = other
        sale = self._operation("sell", 4, 110, days=1)
        self.assertEqual(sale.asset_account_id, self.asset_account)
        buy = self._operation("buy", 4, 110, days=1, account_id=self.bank_account.id)
        self.assertEqual(buy.asset_account_id, self.asset_account)
        self._assert_books()
        new = self._operation("buy", 1, 100, instrument_id=self.instrument.copy().id)
        self.assertEqual(new.asset_account_id, other)

    def test_product_is_validated(self):
        product = self._new_service(self.asset_account)
        self.type_test.product_id = product
        expense = self.company_data["default_account_expense"]
        bank = self.company_data["default_journal_bank"].default_account_id
        for vals in ({"type": "consu"}, {"property_account_expense_id": expense.id},
                     {"property_account_expense_id": bank.id}, {"property_account_expense_id": False}):
            with self.subTest(vals=vals):
                bad = self._new_service(self.asset_account, **vals)
                with self.assertRaises(ValidationError):
                    self.type_test.product_id = bad
        # Changed afterwards: refused when confirming.
        product.with_company(self.company_a).property_account_expense_id = expense
        with self.assertRaises(UserError):
            self._operation("buy", 1, 1)
        self.type_test.product_id = False
        with self.assertRaisesRegex(UserError, "has no product"):
            self._operation("buy", 1, 1)

    def test_taxes_included_are_refused(self):
        tax = self.charge_product.supplier_taxes_id.copy({
            "name": "Included", "price_include_override": "tax_included"})
        with self.assertRaises(ValidationError):
            self._operation("buy", 1, 10, confirm=False, **self._charges(5, tax_ids=[Command.set(tax.ids)]))

    # ------------------------------------------------------------------
    # Locks, drafts, payments
    # ------------------------------------------------------------------
    def test_period_locked_while_in_draft(self):
        self.company_a.investment_posting_mode = "draft"
        buy = self._operation("buy", 10, 100, **self._charges(5))
        self.company_a.fiscalyear_lock_date = self.day + timedelta(days=10)
        with self.assertRaisesRegex(UserError, "locked period"):
            buy.asset_move_id.action_post()
        # The bill of the charges is booked in the next open period.
        buy.charge_move_id.action_post()
        self.assertGreater(buy.charge_move_id.date, self.company_a.fiscalyear_lock_date)

    def test_completing_a_draft_keeps_the_amounts(self):
        self.company_a.investment_posting_mode = "draft"
        buy = self._operation("buy", 10, 100, **self._foreign(1000), **self._charges(5))
        before = self._balances()
        accountant = self.users["accountant"]
        charge = buy.charge_move_id.with_user(accountant).with_context(allowed_company_ids=self.company_a.ids)
        with Form(charge) as form:
            form.invoice_date = self.day + timedelta(days=3)
            form.ref = "A-0001"
        charge.write({"invoice_date_due": self.day + timedelta(days=20)})
        charge.action_post()
        self.assertRecordValues(charge, [{
            "state": "posted", "ref": "A-0001", "invoice_date": self.day + timedelta(days=3),
            "invoice_date_due": self.day + timedelta(days=20), "amount_total": 6.05,
        }])
        self.assertAlmostEqual(charge.invoice_currency_rate, 0.001)
        self.assertEqual(self._balances(), before)

    def test_register_payment(self):
        """One payment for the asset and the charges; for a sale, the net amount."""
        accountant = self.users["accountant"]
        context = {"allowed_company_ids": self.company_a.ids}
        buy = self._operation("buy", 100, 1000, **self._charges(500))
        sale = self._operation("sell", 40, 1150, days=1, **self._charges(230))
        for operation, payment_type in ((buy, "outbound"), (sale, "inbound")):
            self.assertTrue(operation.can_register_payment)
            action = operation.with_user(accountant).with_context(**context).action_register_payment()
            wizard = self.env["account.payment.register"].with_user(accountant).with_context(
                **{**action["context"], **context}).create({"group_payment": True})
            self.assertRecordValues(wizard, [{
                "amount": operation.total_amount, "payment_type": payment_type,
                "journal_id": self.company_data["default_journal_bank"].id,
            }])
            payments = wizard._create_payments()
            self.assertEqual(len(payments), 1)
            self.assertEqual(operation.state, "settled")
            self.assertFalse(operation.can_register_payment)
            with self.assertRaises(UserError):
                operation.action_register_payment()

    def test_payment_that_waits_for_the_statement(self):
        """It has no entry: it cannot be paid twice, nor cancelled leaving the
        payment alone."""
        self._patch_enterprise_payments()
        operation = self._operation("buy", 100, 1000, **self._charges(500))
        action = operation.action_register_payment()
        payment = self.env["account.payment.register"].with_context(**action["context"]).create(
            {"group_payment": True})._create_payments()
        self.assertFalse(payment.move_id)
        self.assertTrue(operation.asset_move_id.amount_residual)
        self.assertEqual(operation.state, "confirmed")
        self.assertFalse(operation.can_register_payment)
        with self.assertRaisesRegex(UserError, "already has a registered payment"):
            operation.action_register_payment()
        with self.assertRaisesRegex(UserError, "Cancel the payment"):
            operation.action_cancel()
        payment.action_cancel()
        self.assertTrue(operation.can_register_payment)
        operation.action_cancel()
        self.assertEqual(operation.state, "cancelled")

    def test_charges_netted_with_a_sale_are_not_credited(self):
        """For Odoo a bill netted with any credit note is reversed."""
        other = {"instrument_id": self.instrument.copy().id}
        self._operation("buy", 10, 100, **other)
        buy = self._operation("buy", 10, 100, **self._charges(5))
        sale = self._operation("sell", 10, 110, days=1, **other)
        lines = (sale.asset_move_id | buy.charge_move_id).line_ids.filtered(
            lambda line: line.account_id == self.payable_account)
        lines.reconcile()
        self.assertFalse(buy.charge_move_id.amount_residual)
        with self.assertRaisesRegex(UserError, "is reconciled"):
            buy.action_cancel()
        self.assertEqual(buy.state, "confirmed")
        self._assert_books()

    def test_several_charges_in_the_cost_to_the_cent(self):
        self.profile_a.measurement_method = "cost"
        for rounding in ("round_per_line", "round_globally"):
            self.company_a.tax_calculation_rounding_method = rounding
            for rate in (1033.333333, 1417.555555, 0.123457, 0.5):
                for amounts in ((1.11, 2.22, 3.33), (0.01, 0.01, 0.01), (7.77, 0.05, 1.03)):
                    with self.subTest(rounding=rounding, rate=rate, amounts=amounts):
                        self._operation(
                            "buy", 7, 12.345, instrument_id=self.instrument.copy().id, **self._foreign(rate),
                            charge_ids=[Command.create({"product_id": self.charge_product.id, "amount": amount})
                                        for amount in amounts])
                        self._assert_books()

    def test_credit_note_of_charges_in_the_cost(self):
        """The credit note must go to the account of the investment too."""
        self.profile_a.measurement_method = "cost"
        expense = self.company_data["default_account_expense"]
        for account in (expense, self.asset_account):
            buy = self._operation("buy", 10, 100, instrument_id=self.instrument.copy().id, **self._charges(5))
            charge = buy.charge_move_id
            credit = charge.with_user(self.users["accountant"]).with_context(
                allowed_company_ids=self.company_a.ids)._reverse_moves([{"date": self.day, "invoice_date": self.day}])
            credit.invoice_line_ids.account_id = account
            credit.action_post()
            lines = (charge | credit.sudo()).line_ids.filtered(lambda line: line.account_id == self.payable_account)
            if not all(lines.mapped("reconciled")):
                lines.reconcile()
            if account == expense:
                with self.assertRaisesRegex(UserError, "do not match"):
                    buy.action_cancel()
            else:
                buy.action_cancel()
                self.assertEqual(buy.state, "cancelled")

    def test_credited_charges_allow_the_cancellation(self):
        buy = self._operation("buy", 10, 100, **self._foreign(1000), **self._charges(5))
        accountant = self.users["accountant"]
        charge = buy.charge_move_id.with_user(accountant).with_context(allowed_company_ids=self.company_a.ids)
        wizard = self.env["account.move.reversal"].with_user(accountant).with_context(
            active_model="account.move", active_ids=charge.ids, allowed_company_ids=self.company_a.ids,
        ).create({"date": self.day, "journal_id": charge.journal_id.id})
        credit = self.env["account.move"].browse(wizard.refund_moves()["res_id"])
        credit.action_post()
        self.assertEqual(charge.payment_state, "reversed")
        buy.action_cancel()
        self.assertEqual(len(buy.charge_move_id.reversal_move_ids), 1)
        self.assertFalse(self._balances())
        self._assert_books()

    def test_transfer_setup_warnings(self):
        settings = self.env["investment.settings"].create({"cost_method": "average", "cost_scope": "account",
                                                           "posting_mode": "auto"})
        self.assertFalse(settings.is_transfer_account_missing or settings.is_transfer_model_missing)
        self.env["account.reconcile.model"].search([
            ("line_ids.account_id", "=", self.company_a.transfer_account_id.id)]).unlink()
        settings.invalidate_recordset()
        self.assertTrue(settings.is_transfer_model_missing)
        self.company_a.transfer_account_id = False
        settings.invalidate_recordset()
        self.assertTrue(settings.is_transfer_account_missing)

    # ------------------------------------------------------------------
    # Analytic distribution
    # ------------------------------------------------------------------
    def _analytic_totals(self):
        self.env.flush_all()
        lines = self.env["account.analytic.line"].search([
            (self.plan._column_name(), "in", (self.analytic_1 | self.analytic_2).ids)])
        column = self.plan._column_name()
        return tuple(
            round(sum(lines.filtered(lambda line: line[column] == account).mapped("amount")), 2)
            for account in (self.analytic_1, self.analytic_2))

    def test_analytic_split_and_cancellation(self):
        distribution = {"analytic_distribution": {str(self.analytic_1.id): 60, str(self.analytic_2.id): 40}}
        self._operation("buy", 100, 1000, **self._charges(500), **distribution)
        self.assertEqual(self._analytic_totals(), (-300, -200))
        sale = self._operation("sell", 40, 1150, days=1, **self._charges(230), **distribution)
        # Result 6000 minus charges 230. Neither the asset nor its result line.
        self.assertEqual(self._analytic_totals(), (3162, 2108))
        asset_lines = sale.move_ids.line_ids.filtered(lambda line: line.account_id == self.asset_account)
        self.assertFalse(any(asset_lines.mapped("analytic_distribution")))
        sale.action_cancel()
        self.assertEqual(self._analytic_totals(), (-300, -200))

    def test_without_analytic(self):
        self._operation("buy", 100, 1000, **self._charges(500))
        sale = self._operation("sell", 40, 1150, days=1)
        self.assertFalse(any(sale.move_ids.line_ids.mapped("analytic_distribution")))
        self.assertFalse(sale.move_ids.line_ids.analytic_line_ids)

    def test_analytic_is_validated(self):
        archived = self.analytic_1.copy({"name": "Archived", "active": False})
        other = self.env["account.analytic.account"].create({
            "name": "B", "plan_id": self.plan.id, "company_id": self.company_b.id})
        for key in (archived.id, other.id, 999999999):
            with self.subTest(key=key), self.assertRaises(UserError):
                self._operation("buy", 1, 10, analytic_distribution={str(key): 100})
        buy = self._operation("buy", 1, 10, analytic_distribution={str(self.analytic_1.id): 100})
        with self.assertRaises(UserError):
            buy.analytic_distribution = False

    def test_mandatory_plan_of_a_withholding(self):
        """Lost as an expense: it needs the plan of its product, as a commission."""
        category = self.env["product.category"].create({"name": "Withholdings"})
        withheld = self._withholding(self.company_data["default_account_expense"], 5)
        self.env["product.product"].browse(withheld[2]["product_id"]).categ_id = category
        self.env["account.analytic.applicability"].create({
            "business_domain": "bill", "analytic_plan_id": self.plan.id, "applicability": "mandatory",
            "company_id": self.company_a.id, "product_categ_id": category.id})
        self._operation("buy", 10, 100)
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self._operation("sell", 1, 110, charge_ids=[withheld])
        full = {"analytic_distribution": {str(self.analytic_1.id): 100}}
        sale = self._operation("sell", 1, 110, charge_ids=[withheld], **full)
        expense = sale.withholding_move_id.line_ids.filtered("product_id")
        self.assertEqual(expense.analytic_distribution, full["analytic_distribution"])

    def test_mandatory_plan(self):
        self.env["account.analytic.applicability"].create([
            {"business_domain": domain, "analytic_plan_id": self.plan.id, "applicability": "mandatory",
             "company_id": self.company_a.id}
            for domain in ("bill", "general")])
        # Without charges nothing needs it: buying is not a cost.
        self.company_a.investment_posting_mode = "draft"
        buy = self._operation("buy", 10, 100)
        buy.asset_move_id.with_context(validate_analytic=True).action_post()
        full = {"analytic_distribution": {str(self.analytic_1.id): 100}}
        with self.assertRaises(UserError):
            self._operation("buy", 10, 100, **self._charges(5))
        with self.assertRaises(UserError):
            self._operation("sell", 1, 110)
        sale = self._operation("sell", 1, 110, **self._charges(5), **full)
        sale.move_ids.with_context(validate_analytic=True).action_post()
        self.assertEqual(set(sale.move_ids.mapped("state")), {"posted"})
