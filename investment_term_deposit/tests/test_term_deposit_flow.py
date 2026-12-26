from datetime import timedelta

from psycopg2 import IntegrityError

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, tagged
from odoo.tools import mute_logger

from .common import TermDepositCommon


@tagged("post_install", "-at_install")
class TestTermDepositFlow(TermDepositCommon):

    def test_term_and_maturity_follow_each_other(self):
        day = self.day
        deposit = self._deposit(constitute=False)
        deposit.term_days = 60
        self.assertEqual(deposit.maturity_date, day + timedelta(days=60))
        self.assertEqual(deposit.interest, 60000)
        deposit.maturity_date = day + timedelta(days=45)
        self.assertEqual((deposit.term_days, deposit.interest), (45, 45000))
        deposit.start_date = day + timedelta(days=5)
        self.assertEqual((deposit.term_days, deposit.maturity_date), (45, day + timedelta(days=50)))
        other = self.env["investment.term.deposit"].create({
            "account_id": self.broker_account.id, "capital": 1000, "nominal_rate": 10, "start_date": day,
            "maturity_date": day + timedelta(days=90)})
        self.assertEqual((other.term_days, other.maturity_date), (90, day + timedelta(days=90)))

    def test_form(self):
        with Form(self.env["investment.term.deposit"]) as form:
            form.account_id = self.broker_account
            form.start_date = self.day
            form.capital = 1000000
            form.nominal_rate = 36.5
            form.maturity_date = self.day + timedelta(days=60)
            self.assertEqual((form.term_days, form.interest), (60, 60000))
            form.term_days = 30
            self.assertEqual(form.interest, 30000)
            form.interest = 30000.05
        deposit = form.save()
        self.assertEqual((deposit.interest, deposit.maturity_amount), (30000.05, 1030000.05))
        self.assertEqual(deposit.journal_id, self.bank_local)

    @mute_logger("odoo.sql_db")
    def test_impossible_values(self):
        for vals in ({"capital": 0}, {"capital": -1}, {"term_days": 0}, {"day_base": 0}, {"nominal_rate": -1},
                     {"interest": -1}, {"maturity_date": self.day - timedelta(days=1)}):
            with self.assertRaises(IntegrityError), self.env.cr.savepoint():
                self._deposit(constitute=False, **vals)

    def test_certificate(self):
        deposit = self._deposit(certificate=" 000123 ")
        self.assertEqual(deposit.certificate, "000123")
        self.assertIn("000123", deposit.instrument_id.name)
        self.assertIn("000123", deposit.purchase_operation_id.asset_move_id.ref)
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"), self.env.cr.savepoint():
            self._deposit(certificate="000123")
        deposit.action_cancel()
        again = self._deposit()
        again.with_user(self.users["operator"]).certificate = "000123"
        self.assertIn("000123", again.instrument_id.name)
        with self.assertRaises(UserError):
            deposit.certificate = "other"

    def test_states_follow_the_operations(self):
        deposit = self._deposit()
        self.assertEqual(deposit.state, "matured")
        sale = self._collect(deposit)
        with self.assertRaises(UserError):
            deposit.action_cancel()
        # From the operation, without going through the term deposit.
        sale.action_cancel()
        self.assertEqual((deposit.state, deposit.sale_operation_id.id), ("matured", False))
        self._assert_books()
        self.assertNotEqual(self._collect(deposit), sale)
        deposit.action_cancel_collection()
        deposit.purchase_operation_id.action_cancel()
        self.assertEqual(deposit.state, "cancelled")
        self._assert_books()
        for method in ("action_constitute", "action_cancel", "action_cancel_collection", "action_register_payment"):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                getattr(deposit, method)()

    def test_twice(self):
        deposit = self._deposit()
        with self.assertRaises(UserError):
            deposit.action_constitute()
        self._collect(deposit)
        with self.assertRaises(UserError):
            self._collect(deposit)
        self.assertEqual(len(self.env["investment.operation"].search([("instrument_id", "=", deposit.instrument_id.id)])), 2)

    def test_terms_are_fixed(self):
        deposit = self._deposit()
        for vals in ({"capital": 1}, {"interest": 1}, {"term_days": 1}, {"maturity_date": self.day}, {"nominal_rate": 1},
                     {"account_id": self.bank_account.id}, {"currency_id": self.foreign.id}):
            with self.assertRaises(UserError):
                deposit.write(vals)
        with self.assertRaises(UserError):
            deposit.unlink()
        self._deposit(constitute=False).unlink()

    def test_only_its_own_operations(self):
        """Nothing else can move the instrument of a deposit."""
        deposit = self._deposit()
        for kind, vals in (("buy", {"price": 1000000}), ("sell", {"price": 1030000}), ("opening", {"price": 1}),
                           ("transfer", {"dest_account_id": self.bank_account.id}), ("dividend", {"price": 1})):
            operation = self._operation(kind, 1, days=40, confirm=False, instrument_id=deposit.instrument_id.id, **vals)
            with self.assertRaises(UserError), self.env.cr.savepoint():
                operation.action_confirm()
            if kind in ("buy", "sell"):
                operation.price = 0
                with self.assertRaises(UserError), self.env.cr.savepoint():
                    operation.action_wait()
        split = self.env["investment.operation"].create({
            "operation_type": "split", "instrument_id": deposit.instrument_id.id, "trade_date": self.day, "ratio_new": 2})
        with self.assertRaises(UserError), self.env.cr.savepoint():
            split.action_confirm()
        change = self.env["investment.cost.change"].create({
            "instrument_ids": deposit.instrument_id.ids, "date": fields.Date.today(), "cost_method": "fifo", "reason": "x"})
        with self.assertRaises(UserError), self.env.cr.savepoint():
            change.action_change()
        self.assertNotIn(deposit.instrument_id, change.available_instrument_ids)
        self._assert_books()

    def test_instrument_type(self):
        vals = {"name": "By hand", "type_id": self.deposit_type.id}
        with self.assertRaises(ValidationError):
            self.env["investment.instrument"].create(vals)
        with self.assertRaises(ValidationError):
            self.instrument.type_id = self.deposit_type
        with self.assertRaises(UserError):
            self.type_test.behavior = "deposit"
        self._deposit()
        with self.assertRaises(UserError):
            self.deposit_type.behavior = "quantity"

    def test_maturity_notice(self):
        """Once for each deposit, however many times the cron runs."""
        self.company_a.investment_deposit_notice_days = 3
        today = fields.Date.context_today(self.env.user)
        user = self.users["operator"]
        soon, later = (self._deposit(
            constitute=False, start_date=today - timedelta(days=10), term_days=days, user_id=user.id) for days in (13, 14))
        self.assertFalse(soon.activity_ids)
        (soon | later).action_constitute()
        self.assertEqual((soon | later).mapped("state"), ["active", "active"])
        for _run in range(2):
            self.env["investment.term.deposit"]._cron_check_maturity()
        self.assertEqual(len(soon.activity_ids), 1)
        self.assertEqual((soon.activity_ids.user_id, soon.activity_ids.date_deadline), (user, soon.maturity_date))
        self.assertFalse(later.activity_ids)
        soon.action_cancel()
        self.assertFalse(soon.activity_ids)

    def test_cron_marks_the_matured(self):
        deposit = self._deposit()
        deposit.sudo().state = "active"
        # The state is only informative: it can be collected before the cron runs.
        self.env["investment.term.deposit"]._cron_check_maturity()
        self.assertEqual((deposit.state, len(deposit.activity_ids)), ("matured", 1))
        self._collect(deposit)
        self.assertFalse(deposit.activity_ids)

    def test_settings(self):
        settings = self.env["investment.settings"].with_user(self.users["admin"]).create({})
        self.assertEqual(settings.deposit_notice_days, 3)
        settings.deposit_notice_days = 7
        settings.execute()
        self.assertEqual(self.company_a.investment_deposit_notice_days, 7)

    def test_date_filters(self):
        """The filters do not depend on the cron."""
        deposit = self._deposit()
        deposit.sudo().state = "active"
        view = self.env["investment.term.deposit"].get_view(view_type="search")["arch"]
        domains = {name: domain for name, domain in __import__("re").findall(r'name="(\w+)" domain="([^"]+)"', view)}
        for name, expected in (("not_collected", True), ("active_deposits", False), ("next_days", False)):
            domain = __import__("ast").literal_eval(domains[name].replace("&lt;", "<").replace("&gt;", ">"))
            self.assertEqual(deposit in deposit.search(domain), expected, name)
