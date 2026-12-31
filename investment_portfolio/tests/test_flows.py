from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, LockError, UserError, ValidationError
from odoo.fields import Command
from odoo.tests import tagged

from .common import InvestmentCommon

MIXIN = "odoo.addons.investment_portfolio.models.investment_record_mixin"


@tagged("post_install", "-at_install")
class TestFlows(InvestmentCommon):
    """What every record with a flow shares, and the checks around it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()

    def _valuation(self, days=0, confirm=False):
        valuation = self.env["investment.valuation"].create({
            "company_id": self.company_a.id, "date": self.day + timedelta(days=days)})
        valuation.action_calculate()
        if confirm:
            valuation.action_confirm()
        return valuation

    def _assert_refuses(self, message, func, error=UserError):
        """``assertRaises`` alone does not undo what was before the error."""
        with self.assertRaisesRegex(error, message), self.env.cr.savepoint():
            func()

    # ------------------------------------------------------------------
    # Lock, number and trace of the rejections
    # ------------------------------------------------------------------
    def test_a_record_in_use_is_rejected(self):
        operation = self._operation("buy", 100, 1000, confirm=False)
        self._operation("buy", 1, 1000)
        self._set_price(1100)
        valuation = self._valuation()
        for record in (operation, valuation):
            with patch.object(type(record), "lock_for_update", side_effect=LockError("in use")):
                self._assert_refuses("Another user is working", record.action_confirm)
            self.assertEqual(record.state, "draft")

    def test_a_holding_in_use_is_rejected(self):
        operation = self._operation("buy", 100, 1000, confirm=False)
        with patch.object(self.env.registry["investment.cost.pool"], "lock_for_update", side_effect=LockError("in use")):
            self._assert_refuses("Another operation is using", operation.action_confirm)

    def test_state_is_checked_after_the_lock(self):
        """Every state has to be a whole one: a part of its name is not enough."""
        operation = self._operation("buy", 100, 1000)
        for states in (("draft",), ("confirm",), ()):
            self._assert_refuses("not in the right state", lambda names=states: operation._lock_record(*names))
        operation._lock_record("draft", operation.state)

    def test_numbers(self):
        """One sequence for each company, created the first time."""
        operations = [self._operation("buy", 1, 1000) for _index in range(2)]
        year, numbers = operations[0].name.rsplit("/", 1)[0], [int(item.name.rsplit("/", 1)[1]) for item in operations]
        self.assertEqual(year, "OPI/2024")
        self.assertEqual(numbers[1], numbers[0] + 1)
        self._set_price(1100)
        self.assertRegex(self._valuation(confirm=True).name, r"^VAL/2024/\d{5}$")
        sequences = self.env["ir.sequence"].search([
            ("code", "in", ("investment.operation", "investment.valuation")), ("company_id", "=", self.company_a.id)])
        self.assertEqual(sorted(sequences.mapped("name")), ["Investment operations", "Investment valuations"])

    def test_rejections_leave_a_trace(self):
        self._operation("buy", 100, 1000)
        valuation = self._valuation()
        with self.assertLogs(MIXIN, "INFO") as logs:
            self._assert_refuses("no valid price", valuation.action_confirm)
        self.assertIn("Investment valuation %s: confirm rejected, user %s" % (valuation.id, self.env.uid), logs.output[0])
        self.assertNotIn("SHRD", logs.output[0])

    # ------------------------------------------------------------------
    # Valuations
    # ------------------------------------------------------------------
    def test_valuation_rules(self):
        self._operation("buy", 100, 1000)
        self._set_price(1100)
        first, second = self._valuation(confirm=True), self._valuation(1, confirm=True)
        self._assert_refuses("Reverse first the last valuation", first.action_reverse)
        action = second.action_open_documents()
        self.assertEqual(self.env["account.move"].search(action["domain"]), second.move_ids)
        self.assertEqual(second.move_count, len(second.move_ids))
        tomorrow = self.env["investment.valuation"].create({
            "company_id": self.company_a.id, "date": fields.Date.context_today(self.env.user) + timedelta(days=1)})
        self._assert_refuses("cannot be in the future", tomorrow.action_calculate)

    def test_valuation_needs_a_profile(self):
        self._operation("buy", 100, 1000)
        self._set_price(1100)
        valuation = self._valuation()
        self.company_a.investment_profile_id = False
        self._assert_refuses("no accounting profile", valuation.action_confirm)

    def test_valuation_only_for_accountants(self):
        """The right on the record alone is not enough."""
        operator = self.users["operator"]
        valuation = self._valuation()
        with patch.object(type(valuation), "check_access", lambda *args: None):
            for method in ("action_calculate", "action_confirm", "action_reverse"):
                with self.assertRaisesRegex(AccessError, "Only accountants"):
                    getattr(valuation.with_user(operator), method)()

    def test_entry_that_does_not_match(self):
        """The last check of all: nothing is saved."""
        self._operation("buy", 100, 1000)
        self._set_price(1100)
        valuation = self._valuation()
        original = type(valuation.line_ids)._prepare_entry_lines

        def _wrong(line, profile):
            lines = original(line, profile)
            return [{**vals, "balance": vals["balance"] / 2} for vals in lines]

        with patch.object(type(valuation.line_ids), "_prepare_entry_lines", _wrong):
            self._assert_refuses("does not match its lines", valuation.action_confirm)
        self.assertEqual(valuation.state, "draft")
        self.assertFalse(valuation.move_ids)

    # ------------------------------------------------------------------
    # Operations
    # ------------------------------------------------------------------
    def test_documents_that_do_not_match(self):
        operation = self._operation("buy", 100, 1000, confirm=False)
        original = type(operation)._prepare_asset_move_vals

        def _wrong(item, profile):
            vals = original(item, profile)
            vals["invoice_line_ids"][0][2]["price_unit"] /= 2
            return vals

        with patch.object(type(operation), "_prepare_asset_move_vals", _wrong):
            self._assert_refuses("do not match its cost", operation.action_confirm)
        self.assertEqual(operation.state, "draft")
        self.assertFalse(self._pool(self.broker_account))

    def test_split_too_small_for_the_holding(self):
        self._operation("buy", 0.000001, 1000000000)
        split = self._operation(
            "split", 0, confirm=False, account_id=False, ratio_new=1.1, ratio_old=1)
        self._assert_refuses("too small for this ratio", split.action_confirm)

    def test_opening_book_value_is_not_negative(self):
        opening = self._operation("opening", 10, 100, confirm=False, opening_book_value=-1)
        self._assert_refuses("cannot be negative", opening.action_confirm)

    def test_cost_change_values(self):
        self._operation("buy", 100, 1000)
        vals = {"account_id": False, "reason": "Test", "new_cost_method": "fifo", "new_cost_scope": "company"}
        change = self._operation("cost_change", 0, confirm=False, **{**vals, "new_cost_scope": False})
        self._assert_refuses("Choose the new cost method", change.action_confirm)
        change = self._operation("cost_change", 5, confirm=False, **vals)
        self._assert_refuses("applies to every account", change.action_confirm)
        wizard = self.env["investment.cost.change"].create({"instrument_ids": [], "reason": "Test"})
        self._assert_refuses("Choose at least one", wizard.action_change)

    # ------------------------------------------------------------------
    # Documents
    # ------------------------------------------------------------------
    def test_documents_are_not_deleted(self):
        """Nor receive the lines of other document."""
        self.company_a.investment_posting_mode = "draft"
        document = self._operation("buy", 100, 1000).asset_move_id
        other = self.env["account.move"].create({
            "move_type": "in_invoice", "partner_id": self.broker.id,
            "invoice_line_ids": [Command.create({"name": "Other", "price_unit": 1, "tax_ids": []})]})
        self.assertEqual(document.state, "draft")
        self._assert_refuses("investment", document.unlink)
        self._assert_refuses("investment", lambda: other.invoice_line_ids.write({"move_id": document.id}))
        self._assert_refuses("investment", document.invoice_line_ids.unlink)

    # ------------------------------------------------------------------
    # Masters
    # ------------------------------------------------------------------
    def test_product_of_other_company_or_currency(self):
        product = self.asset_products[self.company_b]
        with self.assertRaisesRegex(ValidationError, "belongs to another company"):
            product._get_investment_account(self.company_a)
        account = self.env["account.account"].create({
            "name": "Foreign asset", "code": "TINVF", "account_type": "asset_current", "currency_id": self.foreign.id})
        with self.assertRaisesRegex(ValidationError, "only accepts one foreign currency"):
            self._new_service(account)._get_investment_account(self.company_a)

    def test_reference_listings(self):
        dollar = self.env["investment.fx.rate"]._get_dollar()
        dollar.active = True
        Listing = self.env["investment.instrument.listing"]
        own = self.instrument.copy({"company_id": self.company_b.id})
        others = [Listing.create({"instrument_id": item.id, "code": "REFD", "currency_id": dollar.id})
                  for item in (own, self.instrument.copy(), self.instrument.copy())]
        self._assert_refuses(
            "belongs to another company", lambda: self.company_a.write({"investment_mep_listing_id": others[0].id}),
            ValidationError)
        self._assert_refuses(
            "must be of the same instrument", lambda: self.company_a.write({
                "investment_mep_listing_id": others[1].id, "investment_ccl_listing_id": others[2].id}), ValidationError)

    def test_withholding_needs_an_expense_account(self):
        self._operation("buy", 100, 1000)
        product = self._new_service(self.company_data["default_account_expense"], is_investment_withholding=True)
        self.profile_a.charge_product_ids = [Command.link(product.id)]
        sale = self._operation("sell", 10, 1100, days=1, confirm=False, charge_ids=[
            Command.create({"product_id": product.id, "amount": 5})])
        with patch.object(self.env.registry["product.template"], "get_product_accounts", lambda *args, **kwargs: {"expense": False}):
            self._assert_refuses("has no expense account", sale.action_confirm)

    def test_change_of_journal_is_logged(self):
        other = self.company_data["default_journal_bank"].copy()
        line = self.broker_account.journal_line_ids
        line.journal_id = other
        bodies = "".join(self.broker_account.message_ids.mapped("body"))
        self.assertIn("Journal removed", bodies)
        self.assertIn(other.name, bodies)

    def test_change_of_official_rate_of_a_waiting_operation(self):
        """Back to draft, the rate is proposed again."""
        self.env["res.currency.rate"].search([("currency_id", "=", self.foreign.id)]).unlink()
        operation = self._operation("buy", 10, 0, confirm=False, currency_id=self.foreign.id)
        operation.action_wait()
        self.assertTrue(operation.is_rate_pending)
        operation.rate = 900
        self.assertFalse(operation.is_rate_pending)
        operation.rate = 0
        self.assertTrue(operation.is_rate_pending)
        self.env["res.currency.rate"].create({
            "currency_id": self.foreign.id, "company_id": self.company_a.id, "name": self.day - timedelta(days=1),
            "inverse_company_rate": 800})
        operation.action_stop_waiting()
        self.assertRecordValues(operation, [{"state": "draft", "rate": 800, "is_rate_pending": False}])
