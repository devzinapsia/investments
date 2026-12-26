from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import InvestmentCommon

RULES = [(method, scope) for method in ("average", "fifo") for scope in ("account", "company")]


@tagged("post_install", "-at_install")
class TestCostChange(InvestmentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()
        cls.admin = cls.users["admin"]
        cls.env["investment.fx.rate"].create([
            {"company_id": cls.company_a.id, "rate_type": "mep", "date": cls.day + timedelta(days=days), "rate": rate}
            for days, rate in ((0, 1000), (1, 1150), (2, 1300), (6, 1700))])

    def _change(self, method, scope, days, user=None, **vals):
        action = self.env["investment.cost.change"].with_user(user or self.admin).create({
            "instrument_ids": self.instrument.ids, "cost_method": method, "cost_scope": scope, "reason": "New policy",
            "date": self.day + timedelta(days=days), **vals}).action_change()
        self._assert_books()
        return self.env["investment.operation"].search(action["domain"])

    def _position(self, days):
        result = []
        for currency in ("company", "mep"):
            # The context is not part of the cache of the fields.
            self.env.flush_all()
            self.env.invalidate_all()
            result.append(self.env["investment.position.report"].with_context(
                investment_position_date=fields.Date.to_string(self.day + timedelta(days=days)),
                investment_position_currency=currency,
            ).search([("company_id", "=", self.company_a.id)]).sorted(lambda line: line.account_id.id).read([
                "account_id", "quantity", "cost", "book_value", "cost_display", "has_cost", "cost_method", "cost_scope"]))
        return result

    def _totals(self, days):
        """Quantity by account, and cost, book value and dollars of the company."""
        local, mep = self._position(days)
        self.assertTrue(all(line["has_cost"] and line["cost_display"] < line["cost"] for line in mep))
        return (
            [(line["account_id"], round(line["quantity"], 6)) for line in local],
            *(round(sum(line[name] for line in lines), 1 if name == "cost_display" else 2)
              for lines, name in ((local, "cost"), (local, "book_value"), (mep, "cost_display"))))

    def _state(self):
        self.env.flush_all()
        self.env.invalidate_all()
        # The pools created by the change stay, empty and without operations.
        pools = self.env["investment.cost.pool"].search([("last_operation_id", "!=", False)])
        return (
            pools.read(["quantity", "cost", "adjustment", "adjustment_currency", "currency_id", "amount_currency",
                        "is_adjustment_mixed", "last_operation_id", "cost_method", "cost_scope"]),
            self.env["investment.lot"].search([("remaining_quantity", "!=", 0)]).read([
                "remaining_quantity", "remaining_cost", "remaining_adjustment", "remaining_amount_currency"]))

    def _history(self, foreign):
        vals = self._foreign(1000) if foreign else {}
        self._operation("buy", 7, 33.33, **vals)
        self._operation("buy", 5, 41.17, days=1, account_id=self.bank_account.id, **vals)
        self._operation("buy", 3, 52.13, days=2, **({} if foreign == "mixed" else vals))
        self._operation("sell", 2, 60, days=2, **vals)
        self._operation("transfer", 4, days=2, dest_account_id=self.bank_account.id)
        self._set_price(61.7, 3)
        valuation = self.env["investment.valuation"].create({"date": self.day + timedelta(days=3)})
        valuation.action_calculate()
        valuation.action_confirm()

    def test_every_change(self):
        """Same units, cost, book value and dollars; nothing changes before;
        cancelling goes back; and everything can be sold afterwards."""
        for old in RULES:
            for new in RULES:
                for foreign in (False, True, "mixed"):
                    if old == new:
                        continue
                    with self.subTest(old=old, new=new, foreign=foreign), self.env.cr.savepoint() as savepoint:
                        self.instrument.write({"cost_method": old[0], "cost_scope": old[1]})
                        self._history(foreign)
                        past = [self._position(days) for days in range(4)]
                        before, totals = self._state(), self._totals(4)
                        moves = self.env["account.move"].search_count([])
                        change = self._change(*new, days=4)
                        self.assertRecordValues(change, [{
                            "state": "confirmed", "old_cost_method": old[0], "old_cost_scope": old[1],
                            "reason": "New policy", "confirmed_by_id": self.admin.id}])
                        self.assertEqual(self.env["account.move"].search_count([]), moves)
                        self.assertEqual(self._totals(4), totals)
                        self.assertEqual([self._position(days) for days in range(4)], past)
                        for line in self._position(4)[0]:
                            self.assertEqual((line["cost_method"], line["cost_scope"]), new)
                        change.with_user(self.admin).action_cancel()
                        self.assertEqual(self._state(), before)
                        self.assertEqual(self._totals(4), totals)
                        self._assert_books()
                        self._change(*new, days=4)
                        changed = self._state()
                        self._operation("sell", 1, 50, days=5).action_cancel()
                        self.assertEqual(self._state(), changed)
                        self._operation("buy", 1, 50, days=5)
                        self._operation("transfer", 2, days=5, dest_account_id=self.bank_account.id)
                        self._assert_books()
                        self.assertEqual([self._position(days) for days in range(4)], past)
                        for account, quantity in ((self.broker_account, 3), (self.bank_account, 11)):
                            self._operation("sell", quantity, 70, days=6, account_id=account.id)
                        for pool in self.env["investment.cost.pool"].search([]):
                            self.assertEqual((pool.quantity, pool.cost, pool.adjustment), (0, 0, 0))
                        self._assert_books()
                        savepoint.rollback()

    def test_average_to_fifo_amounts(self):
        """The average becomes the cost of every lot: no result appears."""
        self._operation("buy", 100, 1000)
        self._operation("buy", 100, 2000, days=1)
        self._change("fifo", "account", 2)
        lots = self._pool(self.broker_account).lot_ids.filtered("remaining_quantity").sorted("date")
        self.assertRecordValues(lots, [
            {"date": self.day, "remaining_quantity": 100, "remaining_cost": 150000},
            {"date": self.day + timedelta(days=1), "remaining_quantity": 100, "remaining_cost": 150000}])
        self._operation("buy", 100, 3000, days=3)
        self.assertEqual(self._operation("sell", 200, 3000, days=4).cost_amount, 300000)
        self.assertEqual(self._operation("sell", 100, 3000, days=4).cost_amount, 300000)

    def test_uat_10_unify(self):
        self._operation("buy", 100, 1000)
        self._operation("buy", 100, 1200, account_id=self.bank_account.id)
        self._change("average", "company", 1)
        self.assertEqual(self._operation("sell", 50, 1500, days=2).sale_result, 20000)
        self.assertRecordValues(self.instrument, [{"effective_cost_scope": "company", "cost_scope_source": "operations"}])

    def test_change_after_a_cancelled_one(self):
        """The rule of a cancelled change stays nowhere."""
        for first, second in ((("fifo", "company"), ("average", "company")), (("average", "company"), ("fifo", "company"))):
            with self.subTest(first=first), self.env.cr.savepoint() as savepoint:
                self.instrument.write({"cost_method": second[0], "cost_scope": "account"})
                self._operation("buy", 10, 100)
                self._operation("buy", 10, 300, days=1)
                self._operation("sell", 5, 300, days=2)
                position, totals = self._position(2), self._totals(2)
                self._change(*first, days=3).with_user(self.admin).action_cancel()
                self.assertEqual(self._position(2), position)
                self.assertEqual(self._totals(3), totals)
                self._change(*second, days=3)
                pool = self.env["investment.cost.pool"].search([("quantity", "!=", 0)])
                self.assertRecordValues(pool, [{"cost_method": second[0], "cost_scope": second[1]}])
                self.assertEqual(self._totals(3), totals)
                # 15 left: average 200 each, or 5 at 100 and 10 at 300 with FIFO.
                cost = 1000 if second[0] == "average" else 500
                self.assertEqual(self._operation("sell", 5, 300, days=4).cost_amount, cost)
                self._assert_books()
                savepoint.rollback()

    def test_two_changes(self):
        self._operation("buy", 10, 100)
        self._operation("buy", 10, 300, days=1)
        self._change("fifo", "account", 2)
        self._change("average", "company", 3)
        self._change("fifo", "company", 4)
        self.assertEqual([self._position(days)[0][0]["cost_method"] for days in range(1, 5)],
                         ["average", "fifo", "average", "fifo"])
        self.assertEqual(self._totals(4)[1:3], (4000, 4000))

    def test_rules(self):
        with self.assertRaisesRegex(UserError, "no operations"), self.env.cr.savepoint():
            self._change("fifo", "account", 1)
        self._operation("buy", 10, 100, days=2)
        with self.assertRaisesRegex(UserError, "already has this cost"), self.env.cr.savepoint():
            self._change("average", "account", 3)
        with self.assertRaisesRegex(UserError, "already has an operation"), self.env.cr.savepoint():
            self._change("fifo", "account", 1)
        with self.assertRaisesRegex(UserError, "reason"), self.env.cr.savepoint():
            self._change("fifo", "account", 3, reason="  ")
        change = self._change("fifo", "account", 3)
        # Also in an account that never had the instrument.
        with self.assertRaisesRegex(UserError, "applies to every account"), self.env.cr.savepoint():
            self._operation("buy", 10, 100, days=2, account_id=self.bank_account.id)
        last = self._operation("buy", 10, 100, days=4)
        with self.assertRaisesRegex(UserError, "not the last operation"), self.env.cr.savepoint():
            change.action_cancel()
        last.action_cancel()
        # Neither after a purchase in an account that had nothing by then.
        other = self._operation("buy", 10, 100, days=4, account_id=self.bank_account.id)
        with self.assertRaisesRegex(UserError, "not the last operation"), self.env.cr.savepoint():
            change.action_cancel()
        other.action_cancel()
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            change.with_user(self.users["accountant"]).action_cancel()
        change.action_cancel()

    def test_sold_out_holding(self):
        self._operation("buy", 10, 100)
        self._operation("sell", 10, 100)
        change = self._change("fifo", "company", 1)
        self.assertRecordValues(change.ledger_ids, [{"quantity": 0, "cost": 0}])
        self.assertEqual(self.instrument.effective_cost_method, "fifo")
        later = self._operation("buy", 10, 100, days=2, account_id=self.bank_account.id)
        with self.assertRaisesRegex(UserError, "not the last operation"), self.env.cr.savepoint():
            change.action_cancel()
        later.action_cancel()
        change.action_cancel()
        self.assertEqual(self.instrument.effective_cost_method, "average")

    def test_only_administrators(self):
        self._operation("buy", 10, 100)
        wizard = self.env["investment.cost.change"].with_user(self.admin).create({
            "instrument_ids": self.instrument.ids, "cost_method": "fifo", "reason": "x"})
        Operation = self.env["investment.operation"]
        for role in ("reader", "operator", "accountant"):
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                self._change("fifo", "account", 1, user=self.users[role])
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                wizard.with_user(self.users[role]).action_change()
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                Operation.with_user(self.users[role]).create({
                    "operation_type": "cost_change", "instrument_id": self.instrument.id, "new_cost_method": "fifo",
                    "new_cost_scope": "account", "reason": "x"})
        with self.assertRaises(AccessError):
            Operation.with_user(self.admin).create({
                "operation_type": "cost_change", "instrument_id": self.instrument.id, "old_cost_method": "fifo"})
