from datetime import date
from unittest.mock import patch

from psycopg2.errors import UniqueViolation

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Command
from odoo.tests import Form, tagged
from odoo.tools import mute_logger

from .common import BondCommon


class CollectionCommon(BondCommon):
    """100,000 nominals at 62, and a payment of 2% of income and 10% of
    amortization ten days later (design, sections 4 and 9)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.bond = cls._bond([
            (date(2024, 3, 11), 2, 10), (date(2024, 9, 11), 1.8, 40), (date(2025, 3, 11), 1, 50),
        ], issue_date=date(2023, 9, 11))
        cls.first, cls.second, cls.last = cls.bond.payment_ids.sorted("payment_date")

    def _trade(self, operation_type, quantity, price=0.0, days=0, **vals):
        return self._operation(operation_type, quantity, price, days, **{"instrument_id": self.bond.id, **vals})

    def _collection(self, payment=None, confirm=True, **vals):
        collection = self.env["investment.bond.collection"].create({"payment_id": (payment or self.first).id, **vals})
        if confirm:
            collection.action_confirm()
        return collection

    def _valuation(self, day):
        valuation = self.env["investment.valuation"].create({"company_id": self.company_a.id, "date": day})
        valuation.action_calculate()
        return valuation

    def _state(self):
        self.env.flush_all()
        self.env.invalidate_all()
        return (
            self.env["investment.cost.pool"].search([]).read(["quantity", "cost", "adjustment", "last_operation_id"]),
            self.env["investment.lot"].search([]).read(["remaining_quantity", "remaining_cost", "remaining_adjustment"]))

    def _status(self, payment):
        self.env.invalidate_all()
        return payment.status


@tagged("post_install", "-at_install")
class TestBondCollection(CollectionCommon):

    def test_b_03_income_and_amortization(self):
        """Two accounts, per account and unified, average and FIFO."""
        for method in ("average", "fifo"):
            for scope in ("account", "company"):
                with self.subTest(method=method, scope=scope), self.env.cr.savepoint() as savepoint:
                    self.bond.write({"cost_method": method, "cost_scope": scope})
                    self._trade("buy", 60000, 62)
                    self._trade("buy", 40000, 62, account_id=self.bank_account.id)
                    before = self._state()
                    collection = self._collection()
                    self.assertRecordValues(collection, [{
                        "state": "confirmed", "income_amount": 2000, "amortization_amount": 10000, "net_amount": 12000,
                        "payment_date": date(2024, 3, 11), "record_date": date(2024, 3, 10)}])
                    self.assertTrue(collection.name.startswith("COB/2024/"))
                    self.assertRecordValues(collection.line_ids.sorted(lambda item: item.account_id.id), [
                        {"account_id": self.broker_account.id, "quantity": 60000, "income_amount": 1200,
                         "amortization_amount": 6000, "sale_result": 2280},
                        {"account_id": self.bank_account.id, "quantity": 40000, "income_amount": 800,
                         "amortization_amount": 4000, "sale_result": 1520}])
                    operations = collection.line_ids.operation_id
                    self.assertEqual(set(operations.mapped("state")), {"confirmed"})
                    self.assertEqual(set(operations.mapped("trade_date")), {date(2024, 3, 11)})
                    self.assertEqual(operations.bond_collection_id, collection)
                    self.assertEqual(sum(operations.asset_move_id.mapped("amount_total")), 12000)
                    pools = self.env["investment.cost.pool"].search([("instrument_id", "=", self.bond.id)])
                    self.assertEqual((sum(pools.mapped("quantity")), sum(pools.mapped("cost"))), (100000, 55800))
                    self._assert_books()
                    collection.action_cancel()
                    self.assertEqual(self._state(), before)
                    self.assertEqual(set(operations.mapped("state")), {"cancelled"})
                    self._assert_books()
                    # And once more.
                    self.assertEqual(self._collection().state, "confirmed")
                    savepoint.rollback()

    def test_b_05_whole_life(self):
        for method in ("average", "fifo"):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.bond.write({"cost_method": method, "cost_scope": "company"})
                self._trade("buy", 60000, 62)
                self._trade("buy", 40000, 70, days=1, account_id=self.bank_account.id)
                result = sum(sum(self._collection(payment).line_ids.mapped("sale_result"))
                             for payment in (self.first, self.second, self.last))
                # 100,000 back for a cost of 37,200 + 28,000.
                self.assertAlmostEqual(result, 100000 - 65200, 2)
                pool = self._pool(instrument=self.bond)
                self.assertRecordValues(pool, [{"quantity": 0, "cost": 0, "adjustment": 0}])
                self._assert_books()
                with self.assertRaisesRegex(UserError, "Cancel first"):
                    self.bond.payment_ids.collection_ids.sorted("payment_date")[0].action_cancel()
                self.bond.payment_ids.collection_ids.action_cancel()
                self.assertEqual(pool.cost, 65200)
                self._assert_books()
                savepoint.rollback()

    def test_b_06_sold_after_the_record_date(self):
        self.first.record_date = date(2024, 3, 8)
        self._trade("buy", 100000, 62)
        self._trade("sell", 100000, 63, days=9)
        self.assertEqual(self._collection(confirm=False).line_ids.quantity, 100000)
        self.first.collection_ids.unlink()
        collection = self._collection()
        self.assertRecordValues(collection.line_ids, [{"quantity": 100000, "sale_result": 10000}])
        self._assert_books()

    def test_b_07_bought_after_the_record_date(self):
        self.first.record_date = date(2024, 3, 8)
        for method, cost in (("fifo", 6200), ("average", 5933.33)):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.bond.cost_method = method
                self._trade("buy", 100000, 62)
                self._trade("buy", 50000, 54, days=9)
                line = self._collection().line_ids
                self.assertEqual((line.quantity, line.income_amount), (100000, 2000))
                self.assertAlmostEqual(line.operation_id.cost_amount, cost, 2)
                self._assert_books()
                savepoint.rollback()

    def test_not_held_at_the_record_date(self):
        self._trade("buy", 1000, 62, days=10)
        with self.assertRaisesRegex(UserError, "nothing to collect"), self.env.cr.savepoint():
            self._collection()
        self.assertEqual(self._status(self.first), "none")
        self.assertEqual(self._status(self.second), "overdue")

    def test_b_08_withholdings_and_corrected_amounts(self):
        self._trade("buy", 100000, 62)
        collection = self._collection(confirm=False)
        with Form(collection) as form:
            with form.charge_ids.new() as charge:
                charge.product_id = self.charge_product
                charge.amount = 50
            with form.line_ids.edit(0) as line:
                line.income_amount = 1999.5
        self.assertEqual(collection.charge_ids.account_id, self.broker_account)
        self.assertEqual((collection.charges_amount, collection.net_amount), (50, 11949.5))
        collection.action_confirm()
        operation = collection.line_ids.operation_id
        self.assertEqual((operation.income_amount, operation.charges_amount), (1999.5, 50))
        self.assertEqual(operation.cost_amount, 6200)
        self.assertEqual(operation.charge_move_id.amount_untaxed, 50)
        self._assert_books()

    def test_withholdings_have_their_own_document(self):
        self._trade("buy", 100000, 62)
        product = self._new_service(
            self.asset_account.copy({"code": "TWH1"}), is_investment_withholding=True)
        self.profile_a.charge_product_ids += product
        collection = self._collection(confirm=False)
        collection.charge_ids = [(0, 0, {
            "account_id": self.broker_account.id, "product_id": product.id, "amount": 50})]
        collection.action_confirm()
        operation = collection.line_ids.operation_id
        self.assertFalse(operation.charge_move_id)
        self.assertRecordValues(operation.withholding_move_id, [{"amount_total": 50, "state": "posted"}])
        self._assert_books()
        collection.action_cancel()
        self.assertEqual(operation.withholding_move_id.amount_residual, 0)
        self._assert_books()

    def test_foreign_bond(self):
        """One rate for every account, and the income apart from the exchange difference."""
        self.bond.currency_id = self.foreign
        self._trade("buy", 60000, 50, **self._foreign(10))
        self._trade("buy", 40000, 50, account_id=self.bank_account.id, **self._foreign(10))
        with self.assertRaisesRegex(UserError, "exchange rate"), self.env.cr.savepoint():
            self._collection(rate=0)
        collection = self._collection(rate=12)
        self.assertEqual((collection.net_amount, collection.net_company_amount), (12000, 144000))
        operations = collection.line_ids.operation_id
        self.assertEqual(set(operations.mapped("rate")), {12})
        # Cost of 5,000 at 10: result of 5,000 at 12, and 2 for each one of cost.
        self.assertEqual(sum(operations.mapped("sale_result")), 60000)
        self.assertEqual(sum(operations.mapped("fx_result")), 10000)
        self._assert_books()

    def test_all_or_nothing(self):
        self._trade("buy", 60000, 62)
        self._trade("buy", 40000, 62, account_id=self.bank_account.id)
        before = self._state()
        collection = self._collection(confirm=False)
        collection.line_ids.sorted(lambda item: item.account_id.id)[1].quantity = 50000
        with self.assertRaisesRegex(UserError, "cannot collect for"), self.env.cr.savepoint():
            collection.action_confirm()
        self.assertEqual(self._state(), before)
        self.assertEqual(collection.state, "draft")
        self.assertFalse(collection.line_ids.operation_id)

    def test_draft_with_other_holding(self):
        collection = None
        self._trade("buy", 1000, 62)
        collection = self._collection(confirm=False)
        self._trade("buy", 500, 62, days=2, account_id=self.bank_account.id)
        self.env.invalidate_all()
        self.assertTrue(collection.is_changed)
        with self.assertRaisesRegex(UserError, "not the one of this draft"):
            collection.action_confirm()
        collection.action_recalculate()
        self.assertFalse(collection.is_changed)
        self.assertEqual(sum(collection.line_ids.mapped("quantity")), 1500)
        collection.action_confirm()
        self.assertEqual(collection.state, "confirmed")

    def test_transfer_in_the_window(self):
        self.first.record_date = date(2024, 3, 7)
        self._trade("buy", 1000, 62)
        self._trade("transfer", 1000, days=8, dest_account_id=self.bank_account.id)
        with self.assertRaisesRegex(UserError, "moved"):
            self._collection()

    def test_last_payment_with_other_account(self):
        """It had nothing at the record date: its nominals would stay open."""
        for scope in ("account", "company"):
            with self.subTest(scope=scope), self.env.cr.savepoint() as savepoint:
                self.bond.cost_scope = scope
                self._trade("buy", 1000, 62)
                self._collection()
                self._collection(self.second)
                self.last.record_date = date(2025, 3, 5)
                self._trade("buy", 10, 62, trade_date=date(2025, 3, 7), account_id=self.bank_account.id)
                with self.assertRaisesRegex(UserError, "after the record date"):
                    self._collection(self.last)
                savepoint.rollback()

    def test_order_and_repetition(self):
        self._trade("buy", 1000, 62)
        with self.assertRaisesRegex(UserError, "registered in order"), self.env.cr.savepoint():
            self._collection(self.second)
        self._collection()
        with self.assertRaises(UniqueViolation), mute_logger("odoo.sql_db"), self.env.cr.savepoint():
            self._collection()
            self.env.flush_all()
        self.assertEqual(len(self.first.collection_ids), 1)
        self.first.action_collect()
        self.assertEqual(len(self.first.collection_ids), 1)

    def test_incomplete_schedule(self):
        bond = self._bond([(date(2024, 3, 11), 2, 10)], ticker="INC")
        self._trade("buy", 1000, 62, instrument_id=bond.id)
        with self.assertRaisesRegex(UserError, "not complete"):
            self._collection(bond.payment_ids)

    def test_future_payment(self):
        self._trade("buy", 1000, 62)
        with patch.object(fields.Date, "context_today", lambda *args: date(2024, 3, 10)):
            self.assertEqual(self._status(self.first), "upcoming")
            collection = self._collection(confirm=False)
            with self.assertRaisesRegex(UserError, "before the payment date"):
                collection.action_confirm()

    # ------------------------------------------------------------------
    # Pending payments
    # ------------------------------------------------------------------
    def test_pending_payment_blocks_the_operations(self):
        self._trade("buy", 1000, 62)
        self._trade("buy", 10, 62, days=9)
        for args in (("buy", 10, 62, 10), ("sell", 10, 62, 10), ("sell", 10, 62, 30)):
            with self.assertRaisesRegex(UserError, "not registered"), self.env.cr.savepoint():
                self._trade(*args)
        with self.assertRaisesRegex(UserError, "not registered"), self.env.cr.savepoint():
            self._trade("transfer", 10, days=10, dest_account_id=self.bank_account.id)
        with self.assertRaisesRegex(UserError, "not registered"), self.env.cr.savepoint():
            self.env["investment.operation"].create({
                "operation_type": "cost_change", "instrument_id": self.bond.id, "trade_date": self._day(12),
                "new_cost_method": "fifo", "new_cost_scope": "account", "reason": "Test"}).action_confirm()
        self._collection()
        self._trade("transfer", 10, days=10, dest_account_id=self.bank_account.id)
        self._trade("sell", 10, 62, days=10)
        # An account without movements could not notice the collection.
        account = self._create_account(name="Third", number="B-3")
        with self.assertRaisesRegex(UserError, "already has the collection"):
            self._trade("buy", 10, 62, days=5, account_id=account.id)

    def test_b_22_pending_payment_in_the_valuation(self):
        self._trade("buy", 100000, 62)
        self._set_price(54, days=20, instrument=self.bond)
        valuation = self._valuation(self._day(20))
        self.assertEqual(valuation.line_ids.issue, "payment")
        with self.assertRaisesRegex(UserError, "payment was not registered"), self.env.cr.savepoint():
            valuation.action_confirm()
        valuation.unlink()
        self._collection()
        valuation = self._valuation(self._day(20))
        valuation.action_confirm()
        # 100,000 at 54 less the 55,800 left: not the loss of the whole coupon.
        self.assertEqual(valuation.result, -1800)
        self._assert_books()

    def test_due_dates(self):
        """What is shown in the calendar: only what the company collects."""
        def _items(company=None):
            self.env.invalidate_all()
            return (company or self.company_a)._get_investment_due_dates(self.day, date(2024, 12, 31))

        self.assertFalse(_items())
        self._trade("buy", 100000, 62)
        first, second = _items()
        self.assertEqual((first["record"], first["date"], first["is_done"]), (self.bond, date(2024, 3, 11), False))
        self.assertIn("12,000.00", first["title"])
        self.assertIn("41,800.00", second["title"])
        self.assertFalse(_items(self.company_b))
        collection = self._collection()
        done = _items()[0]
        self.assertEqual((done["key"], done["is_done"]), (first["key"], True))
        self.assertTrue(done["title"].startswith("Collected"))
        # The same payments, although the schedule is loaded again.
        collection.action_cancel()
        self.bond._replace_schedule([{
            "payment_date": payment.payment_date, "income_amount": payment.income_amount,
            "amortization_amount": payment.amortization_amount} for payment in self.bond.payment_ids])
        self.assertEqual([item["key"] for item in _items()], [first["key"], second["key"]])
        self._trade("sell", 100000, 62, days=1)
        self.assertFalse(_items())

    def test_payment_after_excluding_the_bond(self):
        self._trade("buy", 100000, 62)
        valuation = self._valuation(self._day(20))
        valuation.line_ids.write({"is_excluded": True, "exclusion_reason": "Waiting for the bank"})
        valuation.action_confirm()
        self.assertEqual(self._collection().state, "confirmed")
        self._assert_books()

    def test_incomplete_bonds_in_the_valuation(self):
        bond = self._bond([(date(2024, 3, 11), 2, 10)], ticker="INC")
        self._trade("buy", 1000, 62, instrument_id=bond.id)
        self.assertIn("INC", self._valuation(self._day(5)).incomplete_bonds)

    # ------------------------------------------------------------------
    # Schedule
    # ------------------------------------------------------------------
    def test_b_24_collected_rows_are_fixed(self):
        self._trade("buy", 1000, 62)
        self._collection()
        for action in (
            lambda: self.first.write({"income_amount": 3}),
            lambda: self.first.unlink(),
            lambda: self.second.write({"payment_date": date(2024, 3, 1)}),
            lambda: self.env["investment.bond.payment"].create({
                "instrument_id": self.bond.id, "payment_date": date(2024, 1, 11), "income_amount": 1}),
        ):
            with self.assertRaisesRegex(UserError, "cannot be changed"), self.env.cr.savepoint():
                action()
        rows = [{"payment_date": item.payment_date, "record_date": item.record_date, "nominal_rate": 5,
                 "income_amount": item.income_amount, "amortization_amount": item.amortization_amount}
                for item in self.bond.payment_ids.sorted("payment_date")]
        with self.assertRaisesRegex(UserError, "must be the same"), self.env.cr.savepoint():
            self.bond._replace_schedule([{**rows[0], "income_amount": 9}, *rows[1:]])
        self.bond._replace_schedule([rows[0], {**rows[1], "income_amount": 7}, rows[2]])
        self.assertTrue(self.first.exists())
        self.assertEqual(self.bond.payment_ids.sorted("payment_date").mapped("income_amount"), [2, 7, 1])

    def test_row_of_a_cancelled_collection(self):
        self._trade("buy", 1000, 62)
        collection = self._collection()
        collection.action_cancel()
        self.first.unlink()
        self.env.invalidate_all()
        self.assertFalse(collection.payment_id)
        self.assertRecordValues(collection, [{
            "instrument_id": self.bond.id, "payment_date": date(2024, 3, 11), "income_amount": 20, "net_amount": 120}])

    # ------------------------------------------------------------------
    # Screens
    # ------------------------------------------------------------------
    def test_status_and_search(self):
        Payment = self.env["investment.bond.payment"]
        others = self._bond([(date(2024, 3, 11), 2, 100)], ticker="OTH").payment_ids
        self._trade("buy", 100000, 62)
        self._collection()
        self.env.invalidate_all()
        self.assertRecordValues(self.first, [{"status": "collected", "held_quantity": 100000, "estimated_amount": 12000}])
        self.assertRecordValues(self.second, [{"status": "overdue", "estimated_amount": 41800}])
        draft = self._collection(self.second, confirm=False)
        self.env.invalidate_all()
        rows = [("instrument_id", "in", (self.bond.id, others.instrument_id.id))]
        for operator, value, expected in (
            ("=", "collected", self.first), ("=", "draft", self.second), ("in", ("overdue", "draft"), self.second | self.last),
            ("!=", "none", self.bond.payment_ids), ("=", "none", others), ("in", ("none", "overdue"), others | self.last),
        ):
            self.assertEqual(Payment.search([*rows, ("status", operator, value)]), expected.sorted(), (operator, value))
        self.assertEqual(self.second.collection_id, draft)

    def test_bond_button(self):
        with self.assertRaisesRegex(UserError, "no payments"):
            self.bond.action_collect_payment()
        self._trade("buy", 1000, 62)
        self.assertTrue(self.bond.has_pending_payments)
        action = self.bond.action_collect_payment()
        self.assertEqual(self.env["investment.bond.collection"].browse(action["res_id"]).payment_id, self.first)

    def test_views(self):
        self._trade("buy", 1000, 62)
        self._collection()
        for model, views in (
            ("investment.bond.collection", ("list", "calendar", "pivot", "graph", "form", "search")),
            ("investment.bond.payment", ("list", "calendar", "form", "search")),
        ):
            action = self.env.ref("investment_bond.action_%s" % model.replace(".", "_"))
            self.assertEqual(action.view_mode, ",".join(views[:-1]))
            result = self.env[model].with_user(self.users["reader"]).get_views([(False, view) for view in views])
            self.assertEqual(set(result["views"]), set(views))


@tagged("post_install", "-at_install")
class TestBondNotice(CollectionCommon):

    def setUp(self):
        super().setUp()
        self.company_a.investment_bond_notice_user_id = self.users["operator"]
        self._trade("buy", 1000, 62)
        self.today = date(2024, 3, 5)
        self.patch(fields.Date, "context_today", lambda *args: self.today)

    def _run(self):
        self.env["investment.bond.notice"]._cron_notify_payments()
        self.env.flush_all()
        self.env.invalidate_all()
        return self.bond.activity_ids.filtered(lambda item: item.user_id == self.users["operator"])

    def test_notice(self):
        self.assertFalse(self._run())
        self.today = date(2024, 3, 6)
        activity = self._run()
        self.assertRecordValues(activity, [{
            "user_id": self.users["operator"].id, "date_deadline": date(2024, 3, 11),
            "activity_type_id": self.env.ref("investment_bond.mail_activity_type_payment").id}])
        self.assertEqual(self._run(), activity)
        # Done by hand: it is not created again.
        activity.unlink()
        self.assertFalse(self._run())

    def test_notice_ends_with_the_collection(self):
        self.today = date(2024, 3, 12)
        self.assertEqual(len(self._run()), 1)
        collection = self._collection()
        self.assertFalse(self._run())
        collection.action_cancel()
        self.assertEqual(len(self._run()), 1)

    def test_notice_of_what_was_sold(self):
        self.today = date(2024, 3, 7)
        self.assertEqual(len(self._run()), 1)
        self._trade("sell", 1000, 62, days=6)
        self.assertFalse(self._run())

    def test_notice_with_other_date(self):
        self.today = date(2024, 3, 7)
        self._run()
        self.first.payment_date = date(2024, 3, 12)
        self.assertEqual(self._run().date_deadline, date(2024, 3, 12))
        self.first.unlink()
        self.assertFalse(self._run())

    def test_shared_bond_in_two_companies(self):
        user = self.users["accountant"]
        user.company_ids = [Command.link(self.company_b.id)]
        self.company_b.investment_bond_notice_user_id = user
        account = self._create_account(self.data_b, name="Account B", number="B-9")
        self.env["investment.operation"].with_company(self.company_b).create({
            "operation_type": "buy", "account_id": account.id, "instrument_id": self.bond.id, "trade_date": self.day,
            "quantity": 500, "price": 62, "currency_id": self.local.id, "rate": 1}).action_confirm()
        self.today = date(2024, 3, 11)
        self._run()
        self.assertEqual(self.bond.activity_ids.user_id, user | self.users["operator"])
        self._collection()
        self._run()
        self.assertEqual(self.bond.activity_ids.user_id, user)
        payment_b = self.first.with_company(self.company_b)
        self.assertEqual((payment_b.status, payment_b.held_quantity), ("overdue", 500))
        other = self.env["investment.bond.collection"].with_company(self.company_b).create({"payment_id": self.first.id})
        self.assertEqual((other.company_id, other.line_ids.account_id), (self.company_b, account))
        other.action_confirm()
        self.assertEqual(self._status(self.first), "collected")
        self.assertFalse(self._run())
        self.assertFalse(self.bond.activity_ids)
        # The row is fixed while any of them has it.
        self.first.collection_ids.filtered(lambda item: item.company_id == self.company_a).action_cancel()
        with self.assertRaisesRegex(UserError, "cannot be changed"):
            self.first.income_amount = 5

    def test_settings(self):
        admin = self.users["admin"]
        settings = self.env["investment.settings"].with_user(admin).create({
            "bond_notice_user_id": self.users["reader"].id, "bond_notice_days": 9})
        settings.execute()
        self.assertRecordValues(self.company_a, [{
            "investment_bond_notice_user_id": self.users["reader"].id, "investment_bond_notice_days": 9}])
        for user in (self.plain_user, self.env["res.users"].create({
                "name": "Other company", "login": "bond_other", "company_id": self.company_b.id,
                "company_ids": [Command.set(self.company_b.ids)]})):
            with self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.company_a.investment_bond_notice_user_id = user


@tagged("post_install", "-at_install")
class TestBondCollectionAttacks(CollectionCommon):

    def test_operator_registers_and_accountant_cancels(self):
        self._trade("buy", 1000, 62)
        operator, accountant = self.users["operator"], self.users["accountant"]
        action = self.first.with_user(operator).action_collect()
        collection = self.env["investment.bond.collection"].with_user(operator).browse(action["res_id"])
        collection.action_confirm()
        self.assertEqual((collection.state, collection.confirmed_by_id), ("confirmed", operator))
        with self.assertRaises(AccessError):
            collection.action_cancel()
        with self.assertRaises(AccessError):
            collection.sudo().line_ids.operation_id.with_user(accountant).action_cancel()
        collection.with_user(accountant).action_cancel()
        self.assertEqual(collection.state, "cancelled")

    def test_reader(self):
        self._trade("buy", 1000, 62)
        reader = self.users["reader"]
        with self.assertRaises(AccessError):
            self.first.with_user(reader).action_collect()
        with self.assertRaises(AccessError):
            self.bond.with_user(reader).action_collect_payment()
        collection = self._collection(confirm=False).with_user(reader)
        for action in (
            collection.action_confirm, collection.action_cancel, collection.action_recalculate, collection.unlink,
            lambda: collection.write({"rate": 2}), lambda: collection.line_ids.write({"quantity": 1}),
        ):
            with self.assertRaises(AccessError):
                action()
        self.assertEqual(collection.read(["net_amount"])[0]["net_amount"], 120)
        self.bond.with_user(reader).action_open_payments()
        collection.action_open_operations()
        self.assertFalse(self.env["investment.operation"].with_user(reader).search([], limit=1).action_open_bond_collection()["res_id"])
        with self.assertRaises(AccessError):
            self.first.with_user(self.plain_user).action_collect()

    def test_flow_values_are_protected(self):
        self._trade("buy", 1000, 62)
        operation = self.confirmed.search([("instrument_id", "=", self.bond.id)], limit=1)
        Collection = self.env["investment.bond.collection"].with_user(self.users["operator"])
        for vals in ({"state": "confirmed"}, {"name": "X"}, {"confirmed_by_id": 1}, {"net_amount": 5},
                     {"payment_date": date(2024, 1, 1)}, {"instrument_id": self.instrument.id}):
            with self.assertRaises(AccessError):
                Collection.create({"payment_id": self.first.id, **vals})
        with self.assertRaises(UserError):
            Collection.create({})
        collection = Collection.with_context(default_state="confirmed", default_name="X").create({"payment_id": self.first.id})
        self.assertEqual((collection.state, collection.name), ("draft", False))
        for vals in ({"state": "confirmed"}, {"name": "X"}, {"net_amount": 5}):
            with self.assertRaises(AccessError):
                collection.write(vals)
        for vals in ({"payment_id": self.second.id}, {"company_id": self.company_b.id}):
            with self.assertRaises(UserError):
                collection.write(vals)
        line = collection.line_ids
        for vals in ({"account_id": self.bank_account.id}, {"held_quantity": 9}, {"operation_id": operation.id}):
            with self.assertRaises(AccessError):
                line.write(vals)
            with self.assertRaises(AccessError):
                line.create({"collection_id": collection.id, "quantity": 1, "account_id": self.broker_account.id, **vals})
        with self.assertRaises(AccessError):
            line.with_context(default_account_id=self.bank_account.id, default_operation_id=operation.id).create({
                "collection_id": collection.id, "quantity": 1})
        line.unlink()
        with self.assertRaisesRegex(UserError, "not the one of this draft"):
            collection.action_confirm()
        collection.action_recalculate()
        collection.action_confirm()
        for action in (
            lambda: collection.write({"rate": 5}), lambda: collection.line_ids.write({"quantity": 1}),
            lambda: collection.line_ids.unlink(), collection.unlink, collection.action_recalculate,
            collection.action_confirm,
            lambda: self.env["investment.bond.collection.charge"].with_user(self.users["operator"]).create({
                "collection_id": collection.id, "account_id": self.broker_account.id,
                "product_id": self.charge_product.id, "amount": 1}),
        ):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                action()

    def test_other_company(self):
        account = self._create_account(self.data_b, name="Account B", number="B-9")
        self.env["investment.operation"].with_company(self.company_b).create({
            "operation_type": "buy", "account_id": account.id, "instrument_id": self.bond.id, "trade_date": self.day,
            "quantity": 500, "price": 62, "currency_id": self.local.id, "rate": 1}).action_confirm()
        collection = self.env["investment.bond.collection"].with_company(self.company_b).create({"payment_id": self.first.id})
        accountant = self.users["accountant"]
        self.env.invalidate_all()
        for action in (
            lambda: collection.with_user(accountant).read(["net_amount"]),
            lambda: collection.with_user(accountant).action_confirm(),
            lambda: collection.with_user(accountant).action_cancel(),
            lambda: collection.with_user(accountant).action_recalculate(),
            lambda: collection.with_user(accountant).action_open_operations(),
            lambda: self.env["investment.bond.collection"].with_user(accountant).create({
                "payment_id": self.first.id, "company_id": self.company_b.id}),
        ):
            with self.assertRaises(AccessError):
                action()
        payment = self.first.with_user(accountant)
        self.assertEqual((payment.status, payment.held_quantity, payment.estimated_amount), ("none", 0, 0))
        self.assertFalse(payment.collection_ids)
