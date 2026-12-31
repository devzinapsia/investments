from datetime import timedelta
from itertools import permutations
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.fields import Command
from odoo.tests import Form, tagged
from odoo.tools import mute_logger

from .common import TermDepositCommon


@tagged("post_install", "-at_install")
class TestTermDepositRenewal(TermDepositCommon):
    """Renewals: docs/etapa-3-diseno.md, section 6."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.charge_product.supplier_taxes_id = False

    def _renew(self, deposit, charge=0, user=None, **vals):
        lines = [Command.create({"product_id": self.charge_product.id, "amount": charge})] if charge else []
        wizard = self.env["investment.term.deposit.collect"].with_user(user or self.users["accountant"]).create({
            "deposit_id": deposit.id, "is_renewal": True, "line_ids": lines, **vals})
        action = wizard.action_collect()
        return self.env["investment.term.deposit"].browse(action["res_id"])

    def _residuals(self, old, new):
        sale = old.sale_operation_id
        return tuple(move.amount_residual for move in (
            sale.asset_move_id, sale.charge_move_id, new.purchase_operation_id.asset_move_id))

    def _pay(self, operation, amount):
        action = operation.action_register_payment()
        return self.env["account.payment.register"].with_context(action["context"]).create({
            "amount": amount, "payment_date": self.day + timedelta(days=30)})._create_payments()

    def test_e3_09_capital(self):
        deposit = self._deposit()
        self._value(10)
        new = self._renew(deposit)
        self.assertEqual((deposit.state, deposit.renewed_to_id, new.renewed_from_id), ("renewed", new, deposit))
        self.assertEqual((new.capital, new.start_date, new.term_days, new.interest),
                         (1000000, deposit.maturity_date, 30, 30000))
        self.assertFalse(new.certificate)
        self.assertEqual(self._residuals(deposit, new), (30000, 0, 0))
        self.assertEqual(new.purchase_operation_id.state, "settled")
        self.assertEqual((deposit.can_register_payment, new.can_register_payment), (True, False))
        self.assertEqual((deposit.accrued_interest, deposit.is_index_missing), (30000, False))
        self._assert_books()
        self._pay(deposit.sale_operation_id, 30000)
        self._assert_books()

    def test_capital_and_interest_net_of_withholdings(self):
        deposit = self._deposit(maturity_instruction="renew_all")
        new = self._renew(deposit, 1500)
        self.assertEqual((new.capital, new.maturity_instruction), (1028500, "renew_all"))
        self.assertEqual(self._residuals(deposit, new), (0, 0, 0))
        self.assertEqual((deposit.sale_operation_id | new.purchase_operation_id).mapped("state"), ["settled", "settled"])
        self._assert_books()

    def test_more_capital(self):
        deposit = self._deposit()
        new = self._renew(deposit, 1500, new_capital=1100000)
        self.assertEqual(self._residuals(deposit, new), (0, 0, 71500))
        self.assertTrue(new.can_register_payment)
        self._assert_books()

    def test_foreign_currency(self):
        self._set_rate(1000)
        self._set_rate(1150, 30)
        deposit = self._deposit(10000, 3.65, currency_id=self.foreign.id)
        new = self._renew(deposit)
        self.assertEqual((new.currency_id, new.capital, new.purchase_operation_id.rate), (self.foreign, 10000, 1150))
        self.assertEqual(self._residuals(deposit, new), (30, 0, 0))
        sale = deposit.sale_operation_id
        partial = self.env["investment.term.deposit"]._get_payable_lines(sale.asset_move_id).matched_credit_ids
        self.assertFalse(partial.exchange_move_id)
        self._assert_books()
        new.action_cancel()
        deposit.action_cancel_collection()
        self._assert_books()

    def test_uva(self):
        for days, value in ((0, 1000), (73, 1050)):
            self.env["investment.index"].create({
                "index_type": "uva", "date": self.day + timedelta(days=days), "value": value})
        vals = {"rate": 1, "deposit_type": "uva", "term_days": 73}
        deposit = self._deposit(**vals)
        new = self._renew(deposit)
        self.assertEqual((new.deposit_type, new.capital, new.start_index), ("uva", 1050000, 1050))
        self.assertEqual(self._residuals(deposit, new), (2100, 0, 0))
        new = self._renew(self._deposit(**vals), renewal_type="renew_all")
        self.assertEqual(new.capital, 1052100)
        # Without the index, every amount is entered by hand.
        self.env["investment.index"].search([("value", "=", 1050)]).unlink()
        other = self._deposit(**vals)
        with self.assertRaisesRegex(UserError, "There is no UVA"), self.env.cr.savepoint():
            self._renew(other)
        with self.assertRaisesRegex(UserError, "constitution date"), self.env.cr.savepoint():
            self._renew(other, adjustment=50000, interest=2100)
        self.assertEqual(other.state, "matured")
        self.assertEqual(self._renew(other, adjustment=50000, interest=2100, new_start_index=1050).start_index, 1050)
        self._assert_books()

    def test_undo(self):
        """From the end, and then it can be renewed again."""
        deposit = self._deposit()
        for from_operation in (False, True):
            new = self._renew(deposit, 1500, renewal_type="renew_all")
            with self.assertRaisesRegex(UserError, "was renewed in"), self.env.cr.savepoint():
                deposit.sale_operation_id.action_cancel()
            with self.assertRaisesRegex(UserError, "was renewed in"), self.env.cr.savepoint():
                deposit.with_user(self.users["accountant"]).action_cancel_collection()
            if from_operation:
                new.purchase_operation_id.with_user(self.users["accountant"]).action_cancel()
            else:
                new.with_user(self.users["accountant"]).action_cancel()
            self.assertEqual((new.state, deposit.state, deposit.renewed_to_id.id), ("cancelled", "collected", False))
            self.assertEqual(self._residuals(deposit, new)[:2], (1030000, 1500))
            self.assertEqual(deposit.sale_operation_id.state, "confirmed")
            self._assert_books()
            deposit.with_user(self.users["accountant"]).action_cancel_collection()
            self.assertEqual(deposit.state, "matured")
            self._assert_books()

    def test_undo_with_payments(self):
        deposit = self._deposit()
        new = self._renew(deposit)
        self._pay(deposit.sale_operation_id, 30000)
        new.action_cancel()
        self.assertEqual((deposit.state, new.state), ("collected", "cancelled"))
        self._assert_books()
        # A payment of the new one has to be undone by hand.
        other = self._deposit()
        new = self._renew(other, new_capital=1100000)
        self._pay(new.purchase_operation_id, 70000)
        with self.assertRaises(UserError), self.env.cr.savepoint():
            new.action_cancel()
        self.assertEqual((other.state, self._residuals(other, new)[0]), ("renewed", 0))
        self._assert_books()

    def test_chain(self):
        first = self._deposit()
        second = self._renew(first)
        third = self._renew(second, renewal_type="renew_all")
        self.assertEqual((third.capital, third.start_date), (1030000, self.day + timedelta(days=60)))
        with self.assertRaises(UserError), self.env.cr.savepoint():
            second.purchase_operation_id.action_cancel()
        third.action_cancel()
        second.action_cancel_collection()
        second.action_cancel()
        first.action_cancel_collection()
        self.assertEqual((first | second | third).mapped("state"), ["matured", "cancelled", "cancelled"])
        self._assert_books()

    def test_draft_documents(self):
        """They compensate when they are posted, in any order."""
        self.company_a.investment_posting_mode = "draft"
        for order in permutations(range(3)):
            deposit = self._deposit()
            deposit.purchase_operation_id.move_ids.action_post()
            new = self._renew(deposit, 1500)
            sale, purchase = deposit.sale_operation_id, new.purchase_operation_id
            moves = (sale.asset_move_id, sale.charge_move_id, purchase.asset_move_id)
            for index in order:
                if "draft" in (moves[0] | moves[1] | moves[2]).mapped("state"):
                    self.env.invalidate_all()
                    self.assertFalse(sale.can_register_payment or purchase.can_register_payment)
                    for move in moves:
                        if move.state == "posted" and move.amount_residual:
                            with self.assertRaisesRegex(UserError, "belongs to a renewal"), self.env.cr.savepoint():
                                move.investment_operation_id.action_register_payment()
                            with self.assertRaisesRegex(UserError, "belongs to a renewal"), self.env.cr.savepoint():
                                self.env["account.payment.register"].with_context(
                                    move.action_register_payment()["context"]).create({})._create_payments()
                moves[index].action_post()
            self.assertEqual(sum(self._residuals(deposit, new)), 28500)
            self.assertEqual(moves[2].amount_residual, 0)
            sale.result_move_id.action_post()
            self._assert_books()
        # Undone while they are drafts.
        deposit = self._deposit()
        deposit.purchase_operation_id.move_ids.action_post()
        new = self._renew(deposit)
        with self.assertRaisesRegex(UserError, "was renewed in"), self.env.cr.savepoint():
            deposit.action_cancel_collection()
        new.action_cancel()
        deposit.action_cancel_collection()
        self._assert_books()

    def test_withholdings_wait_for_their_number(self):
        """Nothing is paid until then: the amount would not be the one of the bank."""
        charges_journal = self.profile_a.charges_journal_id
        for renewal_type, left in (("renew_capital", 28500), ("renew_all", 0)):
            deposit = self._deposit()
            with patch.object(self.env.registry["investment.operation"], "_uses_fiscal_documents",
                              lambda _self, journal: journal == charges_journal):
                new = self._renew(deposit, 1500, renewal_type=renewal_type)
                sale, purchase = deposit.sale_operation_id, new.purchase_operation_id
                self.assertEqual((sale.asset_move_id | sale.charge_move_id | purchase.asset_move_id).mapped("state"),
                                 ["posted", "draft", "posted"])
                self.assertEqual(self._residuals(deposit, new)[0], left + 1500)
                self.assertFalse(sale.can_register_payment or purchase.can_register_payment)
                with self.assertRaisesRegex(UserError, "belongs to a renewal"), self.env.cr.savepoint():
                    sale.action_register_payment()
                sale.charge_move_id.action_post()
            self.assertEqual(self._residuals(deposit, new), (left, 0, 0))
            self.assertEqual(sale.can_register_payment, bool(left))
            self._assert_books()

    def test_withholdings_are_compensated(self):
        """With their own document, they never wait for a fiscal number."""
        self.charge_product.is_investment_withholding = True
        charges_journal = self.profile_a.charges_journal_id
        for renewal_type, left in (("renew_capital", 28500), ("renew_all", 0)):
            deposit = self._deposit()
            with patch.object(self.env.registry["investment.operation"], "_uses_fiscal_documents",
                              lambda _self, journal: journal == charges_journal):
                new = self._renew(deposit, 1500, renewal_type=renewal_type)
            sale = deposit.sale_operation_id
            self.assertFalse(sale.charge_move_id)
            self.assertRecordValues(sale.withholding_move_id, [{
                "state": "posted", "amount_total": 1500, "amount_residual": 0,
                "journal_id": self.profile_a.asset_journal_id.id}])
            self.assertEqual(self._residuals(deposit, new)[0], left)
            self.assertEqual(sale.can_register_payment, bool(left))
            new.action_cancel()
            self.assertEqual(sale.withholding_move_id.amount_residual, 1500)
            self._assert_books()

    def test_undone_by_hand_is_respected(self):
        deposit = self._deposit()
        new = self._renew(deposit)
        self.env["investment.term.deposit"]._get_payable_lines(new.purchase_operation_id.asset_move_id).remove_move_reconcile()
        self.assertEqual(self._residuals(deposit, new), (1030000, 0, 1000000))
        new._reconcile_renewal()
        new._reconcile_renewal()
        self.assertEqual(self._residuals(deposit, new), (30000, 0, 0))

    def test_refused(self):
        """Nothing is left halfway."""
        deposit = self._deposit()
        other = self._deposit(certificate="A1")
        for vals in ({"new_capital": 0}, {"new_term_days": 0}, {"new_rate": -1}, {"new_interest": -1}, {"is_early": True},
                     {"new_certificate": other.certificate}, {"date": deposit.maturity_date - timedelta(days=1)}):
            with mute_logger("odoo.sql_db"), self.assertRaises(Exception), self.env.cr.savepoint():
                self._renew(deposit, **vals)
                self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual((deposit.state, deposit.sale_operation_id.id), ("matured", False))
        self._value(45)
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self._renew(deposit)
        self._renew(deposit, date=self.day + timedelta(days=46))
        with self.assertRaises(UserError):
            self._renew(deposit)
        with self.assertRaises(UserError):
            deposit.maturity_instruction = "collect"
        self._assert_books()

    def test_payable_accounts(self):
        deposit = self._deposit()
        self.profile_a.payable_account_id = self.profile_a.payable_account_id.copy({"code": "TPAY1"})
        new = self._renew(deposit)
        self.assertEqual(self._residuals(deposit, new), (30000, 0, 0))

    def test_opening(self):
        deposit = self._deposit(constitute=False)
        self._opening(deposit, 10, load=True, interest=10000)
        new = self._renew(deposit)
        self.assertEqual(self._residuals(deposit, new), (30000, 0, 0))
        self.assertFalse(new.is_opening)
        self._assert_books()

    def test_rights_and_context(self):
        deposit = self._deposit()
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            self._renew(deposit, user=self.users["operator"])
        wizard = self.env["investment.term.deposit.collect"].with_user(self.users["accountant"]).create({
            "deposit_id": deposit.id, "is_renewal": True})
        action = wizard.with_context(
            default_renewed_from_id=self._deposit().id, default_state="collected", default_early_rate=9, default_rate=5,
            default_opening_interest=5, default_certificate="X", default_move_type="entry").action_collect()
        new = self.env["investment.term.deposit"].browse(action["res_id"])
        self.assertEqual((new.renewed_from_id, new.state, new.early_rate, new.certificate, new.opening_interest),
                         (deposit, "matured", 0, False, 0))
        self._assert_books()

    def test_form(self):
        deposit = self._deposit(maturity_instruction="renew_all").with_user(self.users["accountant"])
        with Form(self.env["investment.term.deposit.collect"].with_user(self.users["accountant"]).with_context(
                default_deposit_id=deposit.id, default_is_renewal=True)) as form:
            self.assertEqual((form.date, form.new_capital, form.amount_to_collect), (deposit.maturity_date, 1030000, 0))
            form.renewal_type = "renew_capital"
            self.assertEqual((form.new_capital, form.amount_to_collect, form.new_interest), (1000000, 30000, 30000))
            form.new_capital = 1040000
            self.assertEqual((form.amount_to_collect, form.amount_to_pay, form.new_interest), (0, 10000, 31200))
            form.new_term_days = 60
            self.assertEqual(form.new_maturity_date, deposit.maturity_date + timedelta(days=60))
        form.record.action_collect()
        Form(deposit)
        Form(deposit.renewed_to_id)

    def test_due_dates(self):
        """What is shown in the calendar, in each state."""
        def _items(start=0, end=60):
            return self.company_a._get_investment_due_dates(
                self.day + timedelta(days=start), self.day + timedelta(days=end))

        self._deposit(constitute=False)
        self.assertFalse(_items())
        deposit = self._deposit(certificate="CERT-1")
        [item] = _items()
        self.assertEqual((item["record"], item["date"], item["is_done"]), (deposit, deposit.maturity_date, False))
        self.assertIn("1,030,000.00", item["title"])
        self.assertIn("CERT-1", item["title"])
        self.assertFalse(_items(end=29))
        self.assertFalse(_items(start=31))
        self.assertFalse(self.company_b._get_investment_due_dates(self.day, deposit.maturity_date))
        key = item["key"]
        renewed = self._renew(deposit)
        items = {item["record"]: item for item in _items()}
        self.assertEqual((items[deposit]["key"], items[deposit]["is_done"]), (key, True))
        self.assertTrue(items[deposit]["title"].startswith("Renewed"))
        self.assertFalse(items[renewed]["is_done"])
        other = self._deposit(certificate="CERT-3")
        self._collect(other)
        [item] = [item for item in _items() if item["record"] == other]
        self.assertTrue(item["title"].startswith("Collected"))
        self.assertIn("1,030,000.00", item["title"])
        other.action_cancel_collection()
        [item] = [item for item in _items() if item["record"] == other]
        self.assertFalse(item["is_done"])
