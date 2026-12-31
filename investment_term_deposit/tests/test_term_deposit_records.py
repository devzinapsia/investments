from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, LockError, UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import TermDepositCommon

MIXIN = "odoo.addons.investment_portfolio.models.investment_record_mixin"


@tagged("post_install", "-at_install")
class TestTermDepositRecords(TermDepositCommon):

    def _assert_refuses(self, message, func, error=UserError):
        with self.assertRaisesRegex(error, message), self.env.cr.savepoint():
            func()

    def test_a_deposit_in_use_is_rejected(self):
        deposit = self._deposit(constitute=False)
        with patch.object(type(deposit), "lock_for_update", side_effect=LockError("in use")), \
                self.assertLogs(MIXIN, "INFO") as logs:
            self._assert_refuses("Another user is working", deposit.action_constitute)
        self.assertIn("Investment term deposit %s: constitute rejected" % deposit.id, logs.output[0])
        self.assertEqual(deposit.state, "draft")
        deposit.action_constitute()
        self.assertRegex(deposit.name, r"^PF/2024/\d{5}$")
        self._assert_refuses("not in the right state", deposit.action_constitute)

    def test_rejected_collections_and_openings_leave_a_trace(self):
        deposit = self._deposit()
        with self.assertLogs(MIXIN, "INFO") as logs:
            self._assert_refuses("cannot be collected before", lambda: self._collect(deposit, self.day))
        self.assertIn("collect rejected", logs.output[0])
        draft = self._deposit(constitute=False)
        with self.assertLogs(MIXIN, "INFO") as logs:
            self._assert_refuses("cut-off date must be", lambda: self._opening(draft, -5, load=True))
        self.assertIn("opening balance rejected", logs.output[0])

    def test_operations_of_the_deposit(self):
        deposit = self._deposit()
        self._collect(deposit)
        action = deposit.action_open_operations()
        self.assertEqual(
            self.env["investment.operation"].search(action["domain"]), deposit.sale_operation_id | deposit.purchase_operation_id)
        action = deposit.sale_operation_id.action_open_term_deposit()
        self.assertEqual((action["res_model"], action["res_id"]), (deposit._name, deposit.id))

    def test_notice_of_who_lost_the_access(self):
        """One responsible without access does not stop the others."""
        today = fields.Date.context_today(self.env.user)
        user = self.users["operator"]
        first, second = (self._deposit(start_date=today - timedelta(days=29), user_id=user.id) for _index in range(2))
        original = type(first).activity_schedule

        def _schedule(deposit, *args, **kwargs):
            if deposit == first:
                raise AccessError("no access")
            return original(deposit, *args, **kwargs)

        with patch.object(type(first), "activity_schedule", _schedule), \
                mute_logger("odoo.addons.investment_term_deposit.models.investment_term_deposit"):
            first._cron_check_maturity()
        self.assertEqual((first | second).mapped("is_notified"), [False, True])
        # sudo: an administrator archives the user.
        user.sudo().active = False
        first._cron_check_maturity()
        self.assertFalse(first.is_notified)

    def test_stock_keeps_its_own_labels(self):
        """The accounts and the texts of the interest are only for deposits."""
        self._operation("buy", 100, 1000)
        self._set_price(1100)
        valuation = self._value(0)
        self.assertIn("price", "".join(valuation.move_ids.line_ids.mapped("name")))
        sale = self._operation("sell", 100, 1200, days=1)
        self.assertIn("Sale result", sale.result_move_id.line_ids.mapped("name"))
