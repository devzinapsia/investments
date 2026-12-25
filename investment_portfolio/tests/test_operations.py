from datetime import timedelta

from psycopg2 import IntegrityError

from odoo import fields
from odoo.exceptions import UserError
from odoo.fields import Command
from odoo.tests import Form, tagged
from odoo.tools import mute_logger

from .common import InvestmentCommon


@tagged("post_install", "-at_install")
class TestOperations(InvestmentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()

    def _charges(self, amount):
        return {"charge_ids": [Command.create({"name": "Commission", "amount": amount})]}

    def _assert_result(self, operation, cost, sale, fx=0.0):
        self.assertRecordValues(operation, [{
            "state": "confirmed", "cost_amount": cost, "sale_result": sale, "fx_result": fx,
        }])
        self._assert_books()

    def _assert_rejected(self, func, text=None):
        """Rejected, and nothing is left behind."""
        self.env.flush_all()
        count = self.env["investment.ledger"].search_count([])
        with self.assertRaises(UserError) as error:
            func()
        if text:
            self.assertIn(text, str(error.exception))
        self.assertEqual(self.env["investment.ledger"].search_count([]), count)
        self._assert_books()

    # ------------------------------------------------------------------
    # Acceptance cases
    # ------------------------------------------------------------------
    def test_e1_01_purchase_with_charges(self):
        """Cost and charges. The bills and the VAT come in step 3."""
        buy = self._operation("buy", 100, 1000, **self._charges(500))
        self.assertRecordValues(buy, [{
            "gross_amount": 100000, "charges_amount": 500, "net_amount": 100500, "cost_amount": 100000,
            "profile_id": self.profile_a.id, "confirmed_by_id": self.env.uid,
        }])
        self.assertRecordValues(self._pool(self.broker_account), [{"quantity": 100, "cost": 100000}])
        self._assert_books()

    def test_e1_02_partial_sale(self):
        self._operation("buy", 100, 1000, **self._charges(500))
        sale = self._operation("sell", 40, 1150, days=1, **self._charges(230))
        self.assertRecordValues(sale, [{"gross_amount": 46000, "charges_amount": 230, "net_amount": 45770}])
        self._assert_result(sale, 40000, 6000)
        self.assertRecordValues(self._pool(self.broker_account), [{"quantity": 60, "cost": 60000}])

    def _sell_after_two_purchases(self):
        self._operation("buy", 100, 1000)
        self._operation("buy", 50, 1300, days=1)
        return self._operation("sell", 120, 1400, days=2)

    def test_e1_03_uat_02_average(self):
        self._assert_result(self._sell_after_two_purchases(), 132000, 36000)
        self.assertRecordValues(self._pool(self.broker_account), [{"quantity": 30, "cost": 33000}])

    def test_e1_03_uat_02_fifo(self):
        self.company_a.investment_cost_method = "fifo"
        sale = self._sell_after_two_purchases()
        self._assert_result(sale, 126000, 42000)
        self.assertRecordValues(self._pool(self.broker_account), [{"quantity": 30, "cost": 39000}])
        self.assertEqual(sale.consumption_ids.mapped("quantity"), [100, 20])

    def _sell_from_two_accounts(self):
        self._operation("buy", 100, 1000)
        self._operation("buy", 100, 1200, account_id=self.bank_account.id)
        return self._operation("sell", 50, 1500, days=1)

    def test_e1_04_uat_10_cost_per_account(self):
        self._assert_result(self._sell_from_two_accounts(), 50000, 25000)

    def test_e1_04_uat_10_unified_cost(self):
        self.company_a.investment_cost_scope = "company"
        self._assert_result(self._sell_from_two_accounts(), 55000, 20000)
        self.assertRecordValues(self._pool(), [{"quantity": 150, "cost": 165000}])

    def test_e1_05_unified_sale_above_the_account(self):
        self.company_a.investment_cost_scope = "company"
        self._operation("buy", 100, 1000)
        self._operation("buy", 100, 1000, account_id=self.bank_account.id)
        sale = self._operation("sell", 150, 1500, confirm=False)
        self._assert_rejected(sale.action_confirm, "cannot be taken")
        self.assertEqual(sale.state, "draft")

    def test_e1_06_foreign_currency(self):
        for method in ("average", "fifo"):
            with self.subTest(method=method):
                instrument = self.instrument.copy()
                instrument.cost_method = method
                self._operation("buy", 10, 100, instrument_id=instrument.id, **self._foreign(1000))
                sale = self._operation(
                    "sell", 10, 110, days=1, instrument_id=instrument.id, **self._foreign(1200))
                self._assert_result(sale, 1000000, 120000, 200000)

    def test_e1_07_bought_in_pesos_sold_in_foreign_currency(self):
        self._operation("buy", 100, 1000)
        sale = self._operation("sell", 100, 1, days=1, **self._foreign(1050))
        self._assert_result(sale, 100000, 5000)

    def test_e1_08_no_cents_left(self):
        for method in ("average", "fifo"):
            with self.subTest(method=method):
                instrument = self.instrument.copy()
                instrument.cost_method = method
                # 100 in total for 3 units.
                self._operation("buy", 3, 33.333333, instrument_id=instrument.id)
                sales = self.env["investment.operation"]
                for day in range(1, 4):
                    sales += self._operation("sell", 1, 50, days=day, instrument_id=instrument.id)
                self.assertAlmostEqual(sum(sales.mapped("cost_amount")), 100.00, 2)
                self.assertRecordValues(self._pool(self.broker_account, instrument), [{"quantity": 0, "cost": 0}])
                self._assert_books()

    def test_e1_09_transfer(self):
        for method in ("average", "fifo"):
            with self.subTest(method=method):
                instrument = self.instrument.copy()
                instrument.cost_method = method
                vals = {"instrument_id": instrument.id}
                self._operation("buy", 30, 1000, **vals)
                self._operation("buy", 70, 2000, days=1, **vals)
                transfer = self._operation("transfer", 40, days=2, dest_account_id=self.bank_account.id, **vals)
                self.assertFalse(transfer.sale_result)
                source, dest = self._pool(self.broker_account, instrument), self._pool(self.bank_account, instrument)
                self.assertEqual((source.quantity, dest.quantity), (60, 40))
                # Average: 40 * 1700. FIFO: 30 * 1000 + 10 * 2000.
                self.assertEqual(dest.cost, 68000 if method == "average" else 50000)
                self.assertEqual(source.cost + dest.cost, 170000)
                # The lots keep their original date and cost.
                self.assertEqual(dest.lot_ids.mapped("date"), [self.day, self.day + timedelta(days=1)])
                self.assertEqual(dest.lot_ids.mapped("cost"), [30000, 20000])
                self._assert_books()

    def test_e1_09_transfer_with_unified_cost(self):
        self.company_a.investment_cost_scope = "company"
        self._operation("buy", 100, 1000)
        self._operation("transfer", 40, days=1, dest_account_id=self.bank_account.id)
        self.assertRecordValues(self._pool(), [{"quantity": 100, "cost": 100000}])
        Pool = self.env["investment.cost.pool"]
        for account, quantity in ((self.broker_account, 60), (self.bank_account, 40)):
            self.assertEqual(Pool._get_available_quantity(self.company_a, self.instrument, account), quantity)
        self._assert_books()

    def _snapshot(self):
        self.env.flush_all()
        self.env.invalidate_all()
        pools = self.env["investment.cost.pool"].search([("last_operation_id", "!=", False)])
        lots = pools.lot_ids.filtered("remaining_quantity")
        return (
            pools.read(["quantity", "cost", "currency_id", "amount_currency", "last_operation_id"]),
            lots.read(["remaining_quantity", "remaining_cost", "remaining_amount_currency"]),
        )

    def test_e1_10_cancel(self):
        """Each operation, cancelled in reverse order, restores the state before it."""
        for method in ("average", "fifo"):
            for scope in ("account", "company"):
                with self.subTest(method=method, scope=scope):
                    instrument = self.instrument.copy()
                    instrument.write({"cost_method": method, "cost_scope": scope})
                    states, operations = [], []
                    for operation_type, quantity, price, extra in (
                        ("buy", 7, 33.33, self._foreign(1000)),
                        ("buy", 5, 41.17, self._foreign(1100)),
                        ("sell", 3, 50, self._foreign(1200)),
                        ("buy", 4, 50000, {}),
                        ("transfer", 6, 0, {"dest_account_id": self.bank_account.id}),
                        ("sell", 7, 60, self._foreign(1300)),
                        ("buy", 2, 70, self._foreign(1300)),
                    ):
                        states.append(self._snapshot())
                        operations.append(self._operation(
                            operation_type, quantity, price, days=len(operations), instrument_id=instrument.id,
                            **extra))
                        self._assert_books()
                    self._assert_rejected(operations[2].action_cancel, "not the last operation")
                    for operation, state in zip(reversed(operations), reversed(states)):
                        operation.action_cancel()
                        self.assertEqual(self._snapshot(), state, operation.name)
                        self._assert_books()
                        self.assertEqual(operation.state, "cancelled")
                        self.assertEqual(sum(operation.ledger_ids.mapped("quantity")), 0)
                        self.assertEqual(operation.cancelled_by_id, self.env.user)

    def test_e1_11_backdated(self):
        self._operation("buy", 100, 1000, days=5)
        self._assert_rejected(self._operation("buy", 1, 1000, days=4, confirm=False).action_confirm, "already has")
        # The destination of a transfer has its own order.
        self._operation("buy", 10, 1000, days=1, account_id=self.bank_account.id)
        transfer = self._operation(
            "transfer", 5, days=2, account_id=self.bank_account.id, dest_account_id=self.broker_account.id,
            confirm=False)
        self._assert_rejected(transfer.action_confirm, "already has")
        self._operation("buy", 1, 1000, days=5)

    def test_e1_11_locked_period(self):
        buy = self._operation("buy", 100, 1000)
        late = self._operation("buy", 1, 1000, days=1, confirm=False)
        self.company_a.fiscalyear_lock_date = self.day + timedelta(days=1)
        self._assert_rejected(late.action_confirm, "locked period")
        self._assert_rejected(buy.action_cancel, "locked period")

    def test_e1_11_repeated_reference(self):
        buy = self._operation("buy", 1, 1000, external_ref=" 123 ")
        self.assertEqual(buy.external_ref, "123")
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"), self.env.cr.savepoint():
            self._operation("buy", 1, 1000, external_ref="123", confirm=False)
        self._operation("buy", 1, 1000, external_ref="123", account_id=self.bank_account.id)
        # A cancelled operation can be registered again.
        buy.action_cancel()
        self._operation("buy", 2, 1000, external_ref="123")
        self._operation("buy", 2, 1000, external_ref="  ")

    def test_e1_13_changing_the_settings_keeps_the_pools(self):
        self._operation("buy", 100, 1000)
        self._operation("buy", 50, 1300, days=1)
        self.company_a.write({"investment_cost_method": "fifo", "investment_cost_scope": "company"})
        self._assert_result(self._operation("sell", 120, 1400, days=2), 132000, 36000)
        # Also for an account without operations: fixed per company and instrument.
        self._operation("buy", 1, 1000, days=3, account_id=self.bank_account.id)
        self.assertRecordValues(
            self._pool(self.broker_account) | self._pool(self.bank_account),
            [{"cost_method": "average", "cost_scope": "account"}] * 2)
        other = self.instrument.copy()
        self._operation("buy", 1, 1000, instrument_id=other.id)
        self.assertRecordValues(
            self._pool(instrument=other), [{"cost_method": "fifo", "cost_scope": "company"}])

    # ------------------------------------------------------------------
    # Rules decided for this step
    # ------------------------------------------------------------------
    def test_rule_is_free_again_without_history(self):
        self._operation("buy", 1, 1000).action_cancel()
        self.company_a.investment_cost_method = "fifo"
        self._operation("buy", 1, 1000)
        self.assertEqual(self._pool(self.broker_account).cost_method, "fifo")

    def test_charges_in_the_cost(self):
        """Purchase charges are part of the cost unless measured at fair value;
        the ones billed apart and the ones of a sale never are."""
        self.profile_a.measurement_method = "cost"
        buy = self._operation("buy", 10, 100, **self._foreign(1000), **self._charges(5))
        self.assertEqual(buy.cost_amount, 1005000)
        self.assertEqual(buy.lot_ids.amount_currency, 1005)
        sale = self._operation("sell", 10, 110, days=1, **self._foreign(1000), **self._charges(7))
        self._assert_result(sale, 1005000, 95000)
        self.bank_account.charges_mode = "external"
        buy = self._operation("buy", 10, 100, account_id=self.bank_account.id, **self._charges(5))
        self.assertEqual(buy.cost_amount, 1000)

    def test_mixed_currencies_are_not_split(self):
        """Average cost: once mixed, no exchange difference until sold out."""
        self._operation("buy", 10, 100, **self._foreign(1000))
        self._operation("buy", 10, 100000, days=1)
        sale = self._operation("sell", 10, 110, days=2, **self._foreign(1200))
        self._assert_result(sale, 1000000, 320000)
        self._operation("sell", 10, 110, days=3, **self._foreign(1200))
        self._operation("buy", 10, 100, days=4, **self._foreign(1000))
        self._assert_result(
            self._operation("sell", 10, 110, days=5, **self._foreign(1200)), 1000000, 120000, 200000)

    def test_price_base(self):
        self.instrument.price_base = 100
        self.assertEqual(self._operation("buy", 10000, 80).cost_amount, 8000)

    def test_confirmed_amounts_are_frozen(self):
        buy = self._operation("buy", 100, 1000)
        self.instrument.price_base = 100
        self.instrument.currency_id = self.foreign
        self.env.add_to_compute(buy._fields["gross_amount"], buy)
        self.env.add_to_compute(buy._fields["rate"], buy)
        self.assertRecordValues(buy, [{
            "gross_amount": 100000, "rate": 1, "currency_id": self.company_a.currency_id.id,
        }])

    def test_draft_uses_the_price_base_of_the_moment(self):
        buy = self._operation("buy", 10000, 80, confirm=False)
        self.instrument.price_base = 100
        buy.action_confirm()
        self.assertRecordValues(buy, [{"gross_amount": 8000, "cost_amount": 8000}])

    def test_official_rate(self):
        Rate = self.env["res.currency.rate"]
        Rate.search([("currency_id", "in", (self.foreign | self.company_a.currency_id).ids)]).unlink()
        vals = {"currency_id": self.foreign.id}
        buy = self._operation("buy", 1, 100, confirm=False, **vals)
        self.assertEqual(buy.rate, 0)
        self._assert_rejected(buy.action_confirm, "no exchange rate")
        Rate.create({
            "currency_id": self.foreign.id, "company_id": self.company_a.id, "name": self.day, "rate": 1 / 1000,
        })
        buy = self._operation("buy", 1, 100, days=3, confirm=False, **vals)
        self.assertAlmostEqual(buy.rate, 1000, 4)
        self.assertEqual(buy.rate_date, self.day)
        buy.rate = 1010
        buy.action_confirm()
        self.assertEqual(buy.cost_amount, 101000)

    def test_rate_of_the_company_currency_is_not_enough(self):
        Rate = self.env["res.currency.rate"]
        Rate.search([("currency_id", "in", (self.foreign | self.company_a.currency_id).ids)]).unlink()
        Rate.create({
            "currency_id": self.company_a.currency_id.id, "company_id": self.company_a.id, "name": self.day, "rate": 1,
        })
        buy = self._operation("buy", 1, 100, confirm=False, currency_id=self.foreign.id)
        self.assertEqual((buy.rate, buy.rate_date), (0, False))

    def test_changing_the_type_clears_what_is_hidden(self):
        with Form(self.env["investment.operation"]) as form:
            form.operation_type = "transfer"
            form.account_id = self.broker_account
            form.dest_account_id = self.bank_account
            form.instrument_id = self.instrument
            form.operation_type = "buy"
            form.quantity = 1
            form.price = 10
            with form.charge_ids.new() as charge:
                charge.name = "Fee"
                charge.amount = 1
            form.operation_type = "opening"
        self.assertFalse(form.record.dest_account_id)
        self.assertFalse(form.record.charge_ids)
        form.record.action_confirm()

    def test_steps_are_audited(self):
        buy = self._operation("buy", 1, 1000, confirm=False)
        hostile = {"tracking_disable": True, "mail_notrack": True}
        for method, state in (("action_confirm", "Confirmed"), ("action_cancel", "Cancelled")):
            self.env.flush_all()
            self.cr.flush()
            before = buy.message_ids
            getattr(buy.with_context(**hostile), method)()
            self.env.flush_all()
            self.cr.flush()
            self.env.invalidate_all()
            message = buy.message_ids - before
            self.assertEqual(message.author_id, self.env.user.partner_id)
            values = message.sudo().tracking_value_ids.filtered(lambda value: value.field_id.name == "state")
            self.assertEqual(values.new_value_char, state)

    def test_validations(self):
        tomorrow = fields.Date.context_today(self.env.user) + timedelta(days=1)
        other = self.instrument.copy()
        listing = self.env["investment.instrument.listing"].create({
            "instrument_id": other.id, "code": "OTHER", "currency_id": self.company_a.currency_id.id,
        })
        for operation_type, quantity, price, vals in (
            ("buy", 0, 1000, {}),
            ("buy", 1, 0, {}),
            ("buy", 1, 1000, {"rate": 2}),
            ("buy", 1, 1000, {"trade_date": tomorrow}),
            ("buy", 1, 1000, {"settlement_date": self.day - timedelta(days=1)}),
            ("buy", 1, 1000, {"listing_id": listing.id}),
            ("buy", 1, 1000, {"dest_account_id": self.bank_account.id}),
            ("opening", 1, 1000, self._charges(1)),
            ("transfer", 1, 0, {}),
            ("transfer", 1, 0, {"dest_account_id": self.broker_account.id}),
            ("sell", 1, 1000, {}),
        ):
            with self.subTest(operation_type=operation_type, vals=vals):
                operation = self._operation(operation_type, quantity, price, confirm=False, **vals)
                self._assert_rejected(operation.action_confirm)
        self.company_a.investment_profile_id = False
        self._assert_rejected(self._operation("buy", 1, 1000, confirm=False).action_confirm, "accounting profile")

    def test_confirm_and_cancel_only_once(self):
        buy = self._operation("buy", 1, 1000)
        self._assert_rejected(buy.action_confirm, "right state")
        buy.action_cancel()
        self._assert_rejected(buy.action_cancel, "right state")
        self._assert_rejected(buy.action_confirm, "right state")

    def test_confirm_several_all_or_nothing(self):
        operations = self._operation("sell", 5, 1100, days=1, confirm=False)
        operations += self._operation("buy", 10, 1000, confirm=False)
        operations.action_confirm()
        self.assertEqual(operations.mapped("state"), ["confirmed"] * 2)
        # Together, whatever their ids and the second they were confirmed in.
        operations.action_cancel()
        self.assertEqual(operations.mapped("state"), ["cancelled"] * 2)
        operations = self._operation("buy", 1, 1000, days=2, confirm=False)
        operations += self._operation("sell", 500, 1000, days=3, confirm=False)
        self._assert_rejected(operations.action_confirm)
        self.assertEqual(operations.mapped("state"), ["draft"] * 2)

    def test_confirmed_operations_are_closed(self):
        buy = self._operation("buy", 1, 1000, **self._charges(1))
        for vals in ({"quantity": 2}, {"external_ref": "x"}, {"charge_ids": [Command.clear()]}):
            with self.assertRaises(UserError):
                buy.write(vals)
        for func in (buy.unlink, buy.charge_ids.unlink, lambda: buy.charge_ids.write({"amount": 9})):
            with self.assertRaises(UserError):
                func()
        copy = buy.copy()
        self.assertRecordValues(copy, [{"state": "draft", "name": False, "cost_amount": 0, "ledger_ids": []}])
        copy.unlink()

    def test_number_per_company(self):
        first, second = self._operation("buy", 1, 1000), self._operation("buy", 1, 1000)
        self.assertRegex(first.name, r"^OPI/2024/\d{5}$")
        self.assertEqual(int(second.name[-5:]), int(first.name[-5:]) + 1)

    def test_sale_form_shows_the_estimate(self):
        self._operation("buy", 100, 1000)
        operator = self.users["operator"]
        Operation = self.env["investment.operation"].with_user(operator).with_context(
            allowed_company_ids=self.company_a.ids, default_operation_type="sell")
        with Form(Operation) as form:
            form.account_id = self.broker_account
            form.instrument_id = self.instrument
            form.quantity = 40
            form.price = 1150
            self.assertEqual(form.available_quantity, 100)
            self.assertEqual(form.estimated_cost, 40000)
            self.assertEqual(form.estimated_result, 6000)
            form.quantity = 101
            self.assertEqual(form.estimated_cost, 0)
            form.quantity = 40
        form.record.action_confirm()
        self._assert_result(form.record.with_user(self.env.user), 40000, 6000)
