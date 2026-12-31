from datetime import date, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, LockError, UserError
from odoo.fields import Command
from odoo.tests import tagged
from odoo.tools import mute_logger

from .test_bond_collection import CollectionCommon

MIXIN = "odoo.addons.investment_portfolio.models.investment_record_mixin"


@tagged("post_install", "-at_install")
class TestBondFlows(CollectionCommon):

    def _assert_refuses(self, message, func, error=UserError):
        with self.assertRaisesRegex(error, message), self.env.cr.savepoint():
            func()

    # ------------------------------------------------------------------
    # Cost in dollars of a bond that has paid back a part
    # ------------------------------------------------------------------
    def _set_dollars(self):
        for days, rate in ((0, 1000), (1, 2000), (5, 2000), (10, 2000), (11, 4000)):
            self.env["investment.fx.rate"].create({
                "company_id": self.company_a.id, "rate_type": "mep", "rate": rate, "date": self._day(days)})

    def test_dollar_cost_after_an_amortization(self):
        """37,200 at 1,000 and 28,000 at 2,000 are USD 51.20: 10% goes away
        with the payment, and nothing with its income."""
        self._set_dollars()
        for method in ("average", "fifo"):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.bond.cost_method = method
                self._trade("buy", 60000, 62)
                self._trade("buy", 40000, 70, days=1)
                collection = self._collection()
                self.assertEqual(self._position(9, "mep").cost_display, 51.2)
                self.assertEqual(self._position(10, "mep").cost_display, 46.08)
                collection.action_cancel()
                self.assertEqual(self._position(10, "mep").cost_display, 51.2)
                savepoint.rollback()

    def test_dollar_cost_of_what_the_payment_does_not_reach(self):
        """Bought after the record date. With FIFO only the first lot gives
        its part; the average cannot tell them apart."""
        self._set_dollars()
        self.first.record_date = self._day(4)
        for method, left, sold in (("average", 48.13, 28.88), ("fifo", 47.48, 33.48)):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.bond.cost_method = method
                self._trade("buy", 60000, 62)
                self._trade("buy", 40000, 70, days=5)
                self._collection()
                self.assertEqual(self._position(10, "mep").cost_display, left)
                # And the sale takes them as they were left.
                self._trade("sell", 60000, 70, days=11)
                self.assertAlmostEqual(self._position(11, "mep").cost_display, left - sold, 2)
                savepoint.rollback()

    def test_dollar_cost_without_the_rate_after_an_amortization(self):
        self._trade("buy", 60000, 62)
        self._collection()
        self.env["investment.fx.rate"].create({
            "company_id": self.company_a.id, "rate_type": "mep", "rate": 1000, "date": self._day(10)})
        self.assertFalse(self._position(10, "mep").has_cost)

    # ------------------------------------------------------------------
    # Collections
    # ------------------------------------------------------------------
    def test_a_collection_in_use_is_rejected(self):
        self._trade("buy", 60000, 62)
        collection = self._collection(confirm=False)
        with patch.object(type(collection), "lock_for_update", side_effect=LockError("in use")), \
                self.assertLogs(MIXIN, "INFO") as logs:
            self._assert_refuses("Another user is working", collection.action_confirm)
        self.assertIn("Investment bond collection %s: confirm rejected" % collection.id, logs.output[0])
        collection.action_confirm()
        self.assertRegex(collection.name, r"^COB/2024/\d{5}$")
        self._assert_refuses("not in the right state", collection.action_confirm)

    def test_charges_are_checked(self):
        self._trade("buy", 60000, 62)
        collection = self._collection(confirm=False)
        charge = self.env["investment.bond.collection.charge"].create({
            "collection_id": collection.id, "product_id": self.charge_product.id, "amount": 0})
        self.assertEqual(charge.account_id, self.broker_account)
        self._assert_refuses("greater than zero", collection.action_confirm)
        charge.write({"amount": 10, "account_id": self.bank_account.id})
        self._assert_refuses("one of the accounts", collection.action_confirm)
        charge.unlink()
        collection.action_confirm()
        self.assertEqual(collection.net_amount, 7200)

    # ------------------------------------------------------------------
    # Holidays, names and notices
    # ------------------------------------------------------------------
    def test_change_of_a_holiday_counts_at_once(self):
        Holiday = self.env["investment.holiday"]
        holiday = Holiday.create({"date": date(2030, 5, 1), "name": "Test"})
        self.assertEqual(Holiday._go_back(date(2030, 5, 3), 2), date(2030, 4, 30))
        holiday.date = date(2030, 5, 2)
        self.assertEqual(Holiday._go_back(date(2030, 5, 3), 1), date(2030, 5, 1))
        holiday.unlink()
        self.assertEqual(Holiday._go_back(date(2030, 5, 3), 1), date(2030, 5, 2))

    def test_cer_without_the_base_index(self):
        """An empty base would leave the payment without its adjustment."""
        self.bond.adjustment_index = "cer"
        self._trade("buy", 60000, 62)
        self._assert_refuses("has no base index", lambda: self._collection(confirm=False))

    def test_name_of_a_payment(self):
        self.assertIn("BND1", self.first.display_name)

    def test_notice_of_who_lost_the_access(self):
        """One user without access does not stop the notices of the others."""
        today = fields.Date.context_today(self.env.user)
        bond = self._bond([(today + timedelta(days=2), 1, 100)], "BNDN")
        self._trade("buy", 1000, 90, instrument_id=bond.id)
        self.company_a.write({"investment_bond_notice_user_id": self.users["reader"].id, "investment_bond_notice_days": 5})
        Notice = self.env["investment.bond.notice"]
        with patch.object(type(bond), "activity_schedule", side_effect=AccessError("no access")), \
                mute_logger("odoo.addons.investment_bond.models.investment_bond_notice"):
            Notice._cron_notify_payments()
        self.assertFalse(Notice.search([("payment_id", "in", bond.payment_ids.ids)]))
        # sudo: an administrator takes the company out of the user.
        self.users["reader"].sudo().write({
            "company_id": self.company_b.id, "company_ids": [Command.set(self.company_b.ids)]})
        Notice._cron_notify_payments()
        self.assertFalse(Notice.search([("payment_id", "in", bond.payment_ids.ids)]))
