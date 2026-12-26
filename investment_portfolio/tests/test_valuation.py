from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.fields import Command
from odoo.tests import tagged

from .common import InvestmentCommon


@tagged("post_install", "-at_install")
class TestValuation(InvestmentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()
        Account = cls.env["account.account"].with_company(cls.company_a)
        cls.accounts = {
            name: Account.create({"name": name, "code": "TINR%s" % index, "account_type": kind})
            for index, (name, kind) in enumerate((
                ("holding_gain", "income_other"), ("holding_loss", "expense"), ("exchange_gain", "income_other"),
                ("exchange_loss", "expense"), ("sale_gain", "income_other"), ("sale_loss", "expense")))
        }
        cls.profile_a.write({"%s_account_id" % name: account.id for name, account in cls.accounts.items()})
        cls.accountant = cls.users["accountant"]

    def _valuation(self, days=0, confirm=True):
        valuation = self.env["investment.valuation"].with_user(self.accountant).create({
            "company_id": self.company_a.id, "date": self.day + timedelta(days=days)})
        valuation.action_calculate()
        if confirm:
            valuation.action_confirm()
            self._assert_books()
        return valuation.with_user(self.env.user)

    def _official(self, rate, days=0):
        self.env["res.currency.rate"].create({
            "currency_id": self.foreign.id, "company_id": self.company_a.id, "name": self.day + timedelta(days=days),
            "rate": 1 / rate})

    def _balances(self, valuation):
        """Balance of the entry by account, without the zeros."""
        names = {account: name for name, account in self.accounts.items()}
        return {names.get(line.account_id, "asset"): line.balance for line in valuation.move_ids.line_ids}

    def _state(self):
        """Everything a valuation touches."""
        self.env.flush_all()
        self.env.invalidate_all()
        return (
            self.env["investment.cost.pool"].search([]).read([
                "quantity", "cost", "adjustment", "adjustment_currency", "amount_currency", "is_adjustment_mixed",
                "currency_id", "last_operation_id", "last_valuation_id"]),
            self.env["investment.lot"].search([]).read([
                "remaining_quantity", "remaining_cost", "remaining_adjustment", "remaining_adjustment_currency"]),
            self.env["account.move.line"]._read_group(
                [("company_id", "=", self.company_a.id), ("parent_state", "=", "posted")], ["account_id"], ["balance:sum"],
                having=[("balance:sum", "!=", 0)]),
        )

    def _dollar_listing(self):
        """The instrument is valued with its price in foreign currency."""
        listing = self.env["investment.instrument.listing"].create({
            "instrument_id": self.instrument.id, "code": "SHRDD", "currency_id": self.foreign.id})
        self.instrument.valuation_listing_id = listing

    # ------------------------------------------------------------------
    # Cases of the design, section 8
    # ------------------------------------------------------------------
    def test_e2_02_uat_01_valuation_and_sale(self):
        self._operation("buy", 100, 1000)
        self._set_price(1100)
        valuation = self._valuation()
        self.assertRecordValues(valuation, [{"state": "confirmed", "result": 10000, "price_result": 10000, "fx_result": 0}])
        self.assertEqual(self._balances(valuation), {"asset": 10000, "holding_gain": -10000})
        self.assertRecordValues(valuation.move_ids, [{
            "state": "posted", "date": self.day, "investment_role": "valuation", "journal_id": self.profile_a.misc_journal_id.id}])
        self.assertTrue(valuation.name.startswith("VAL/2024/"))
        draft = self._operation("sell", 40, 1150, days=1, confirm=False)
        self.assertRecordValues(draft, [{"estimated_cost": 40000, "estimated_adjustment": 4000, "estimated_result": 2000}])
        draft.action_confirm()
        self.assertRecordValues(draft, [{
            "cost_amount": 40000, "adjustment_amount": 4000, "sale_result": 2000, "original_result": 6000, "fx_result": 0}])
        self.assertRecordValues(self._pool(self.broker_account), [{
            "quantity": 60, "cost": 60000, "adjustment": 6000, "book_value": 66000}])
        self._assert_books()

    def test_e2_03_fifo_by_lot(self):
        self.instrument.cost_method = "fifo"
        self._operation("buy", 100, 1000)
        self._operation("buy", 50, 1300)
        self._set_price(1400)
        self.assertEqual(self._valuation().result, 45000)
        lots = self._pool(self.broker_account).lot_ids.sorted("id")
        self.assertEqual(lots.mapped("remaining_adjustment"), [40000, 5000])
        sale = self._operation("sell", 100, 1400, days=1)
        self.assertRecordValues(sale, [{"sale_result": 0, "adjustment_amount": 40000, "original_result": 40000}])
        self.assertEqual(self._pool(self.broker_account).book_value, 70000)
        self._assert_books()
        sale.action_cancel()
        self.assertEqual(lots.mapped("remaining_adjustment"), [40000, 5000])
        self._assert_books()

    def test_e2_04_uat_03_price_and_exchange(self):
        for method in ("average", "fifo"):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.instrument.cost_method = method
                self._dollar_listing()
                self._operation("buy", 10, 100, **self._foreign(1000))
                self._set_price(110, 1)
                self._official(1200, 1)
                valuation = self._valuation(1)
                self.assertRecordValues(valuation, [{"price_result": 120000, "fx_result": 200000, "result": 320000}])
                self.assertEqual(self._balances(valuation), {
                    "asset": 320000, "holding_gain": -120000, "exchange_gain": -200000})
                self.assertRecordValues(self._pool(self.broker_account), [{
                    "adjustment_currency": 100, "is_adjustment_mixed": False}])
                # Half at USD 120 and 1300: 5 x (120 - 110) x 1300, and 5 x 110 x (1300 - 1200).
                sale = self._operation("sell", 5, 120, days=2, **self._foreign(1300))
                self.assertRecordValues(sale, [{"sale_result": 65000, "fx_result": 55000, "original_result": 280000}])
                self._assert_books()
                savepoint.rollback()

    def test_e2_05_second_valuation_with_loss(self):
        self._operation("buy", 100, 1000)
        self._set_price(1100)
        self._set_price(1080, 1)
        self._valuation()
        second = self._valuation(1)
        self.assertRecordValues(second.line_ids, [{"previous_value": 110000, "new_value": 108000, "result": -2000}])
        self.assertEqual(self._balances(second), {"asset": -2000, "holding_loss": 2000})

    def test_e2_06_missing_prices(self):
        other = self.instrument.copy({"ticker": "OTHER"})
        self._operation("buy", 100, 1000)
        self._operation("buy", 10, 100, instrument_id=other.id)
        self._set_price(1100)
        self._set_price(200, instrument=other)
        self.company_a.investment_price_max_age = 1
        valuation = self._valuation(1, confirm=False)
        self.assertFalse(valuation.missing_count)
        valuation = self._valuation(2, confirm=False)
        self.assertEqual(valuation.missing_count, 2)
        self._set_price(1150, 2)
        with self.assertRaisesRegex(UserError, "changed"):
            valuation.action_confirm()
        valuation.action_calculate()
        with self.assertRaisesRegex(UserError, "OTHER"):
            valuation.action_confirm()
        as_accountant = valuation.with_user(self.accountant)
        missing = as_accountant.line_ids.filtered("issue")
        self.assertRecordValues(missing, [{"issue": "price", "new_value": 0, "result": 0}])
        with self.assertRaisesRegex(UserError, "reason"), self.env.cr.savepoint():
            missing.is_excluded = True
        with self.assertRaisesRegex(UserError, "Only the holdings"), self.env.cr.savepoint():
            (as_accountant.line_ids - missing).write({"is_excluded": True, "exclusion_reason": "x"})
        as_accountant.line_ids = [Command.update(missing.id, {"is_excluded": True, "exclusion_reason": "Delisted"})]
        self.assertFalse(valuation.missing_count)
        # The reason is kept when it is calculated again.
        as_accountant.action_calculate()
        as_accountant.action_confirm()
        self.assertEqual(valuation.result, 15000)
        self.assertEqual(self._pool(self.broker_account, other).adjustment, 0)
        self.assertIn("Delisted", "".join(valuation.message_ids.mapped("body")))
        self._assert_books()
        # A holding left out is not closed by the valuation.
        self._operation("sell", 1, 100, days=2, instrument_id=other.id)

    def test_e2_13_order(self):
        buy = self._operation("buy", 100, 1000)
        self._set_price(1100, 1)
        valuation = self._valuation(1)
        for days in (0, 1):
            with self.assertRaisesRegex(UserError, "was valued"), self.env.cr.savepoint():
                self._operation("sell", 1, 1, days=days)
        with self.assertRaisesRegex(UserError, "Reverse first the valuation"), self.env.cr.savepoint():
            buy.action_cancel()
        sale = self._operation("sell", 100, 1100, days=2)
        with self.assertRaisesRegex(UserError, "Cancel first"), self.env.cr.savepoint():
            valuation.action_reverse()
        with self.assertRaisesRegex(UserError, "must be after"), self.env.cr.savepoint():
            self._valuation(1)
        sale.action_cancel()
        valuation.action_reverse()
        self._operation("sell", 100, 1100, days=2)
        # Sold out since, but its result depends on the book value.
        with self.assertRaisesRegex(UserError, "after the valuation date"), self.env.cr.savepoint():
            self._valuation(1)
        # What was bought later does not prevent it.
        other = self.instrument.copy()
        self._operation("buy", 1, 1, days=9, instrument_id=other.id)
        self.assertFalse(self._valuation(3, confirm=False).line_ids)

    def test_e2_14_reversal(self):
        for method in ("average", "fifo"):
            for scope in ("account", "company"):
                for foreign in (False, True):
                    with self.subTest(method=method, scope=scope, foreign=foreign), self.env.cr.savepoint() as savepoint:
                        self.instrument.write({"cost_method": method, "cost_scope": scope})
                        vals = self._foreign(1000) if foreign else {}
                        if foreign:
                            self._dollar_listing()
                            self._official(1200, 1)
                            self._official(1100, 2)
                        self._operation("buy", 7, 33.33, **vals)
                        self._operation("buy", 5, 41.17, **vals)
                        self._operation("transfer", 4, dest_account_id=self.bank_account.id)
                        self._set_price(37.77, 1)
                        self._set_price(29.31, 2)
                        self._valuation(1)
                        before = self._state()
                        second = self._valuation(2)
                        self.assertNotEqual(self._state(), before)
                        second.with_user(self.accountant).action_reverse()
                        self.assertEqual(self._state(), before)
                        self._assert_books()
                        self.assertEqual(second.state, "reversed")
                        self.assertEqual(set(second.move_ids.mapped("date")), {self.day + timedelta(days=2)})
                        # The same date can be valued again.
                        self._valuation(2)
                        # And everything can be sold, without leaving cents.
                        for account, quantity in ((self.broker_account, 8), (self.bank_account, 4)):
                            self._operation("sell", quantity, 30, days=3, account_id=account.id, **vals)
                        self.assertEqual(set(self.env["investment.cost.pool"].search([]).mapped("book_value")), {0})
                        self._assert_books()
                        savepoint.rollback()

    # ------------------------------------------------------------------
    # Other rules
    # ------------------------------------------------------------------
    def test_price_in_other_currency_is_not_split(self):
        """Cost in dollars, price in pesos: the split stays closed until the
        holding is sold out."""
        self._operation("buy", 10, 100, **self._foreign(1000))
        self._set_price(110000)
        valuation = self._valuation()
        self.assertRecordValues(valuation, [{"price_result": 100000, "fx_result": 0}])
        self.assertTrue(self._pool(self.broker_account).is_adjustment_mixed)
        self._operation("transfer", 4, days=1, dest_account_id=self.bank_account.id)
        sale = self._operation("sell", 4, 120, days=2, account_id=self.bank_account.id, **self._foreign(1000))
        self.assertRecordValues(sale, [{"fx_result": 0, "sale_result": 40000}])
        self._assert_books()
        self._operation("buy", 1, 100, days=3, account_id=self.bank_account.id, **self._foreign(1000))
        self.assertRecordValues(self._pool(self.bank_account), [{"is_adjustment_mixed": False, "adjustment": 0}])

    def test_transfer_carries_the_adjustment(self):
        for method in ("average", "fifo"):
            with self.subTest(method=method), self.env.cr.savepoint() as savepoint:
                self.instrument.cost_method = method
                self._operation("buy", 100, 1000)
                self._set_price(1100)
                self._valuation()
                transfer = self._operation("transfer", 30, days=1, dest_account_id=self.bank_account.id)
                self.assertRecordValues(self._pool(self.broker_account) | self._pool(self.bank_account), [
                    {"cost": 70000, "adjustment": 7000}, {"cost": 30000, "adjustment": 3000}])
                self._assert_books()
                transfer.action_cancel()
                self.assertEqual(self._pool(self.broker_account).adjustment, 10000)
                self._assert_books()
                savepoint.rollback()

    def test_only_fair_value(self):
        self.profile_a.measurement_method = "cost"
        self._operation("buy", 100, 1000)
        self._set_price(1100)
        valuation = self._valuation(confirm=False)
        self.assertFalse(valuation.line_ids)
        with self.assertRaisesRegex(UserError, "nothing to confirm"):
            valuation.action_confirm()

    def test_draft_changes_nothing_and_confirms_what_was_reviewed(self):
        self._operation("buy", 100, 1000)
        price = self._set_price(1100)
        before = self._state()
        valuation = self._valuation(confirm=False)
        self.assertEqual(self._state(), before)
        price.price = 1200
        with self.assertRaisesRegex(UserError, "changed"), self.env.cr.savepoint():
            valuation.action_confirm()
        price.price = 1100
        self._operation("buy", 1, 1000)
        with self.assertRaisesRegex(UserError, "changed"), self.env.cr.savepoint():
            valuation.action_confirm()
        valuation.date = self.day + timedelta(days=1)
        self.assertFalse(valuation.line_ids or valuation.is_calculated)

    def test_used_price_cannot_change(self):
        self._operation("buy", 100, 1000)
        price = self._set_price(1100)
        price.source = "excel"
        valuation = self._valuation()
        Price = self.env["investment.price"]
        same = {"listing_id": price.listing_id.id, "date": price.date, "source": "excel"}
        for func in (lambda: price.write({"price": 1}), price.unlink, lambda: Price._load_quotes(
                [{**same, "price": 5}], ["listing_id"], "price")):
            with self.assertRaisesRegex(UserError, "confirmed valuation"), self.env.cr.savepoint():
                func()
        # The same file can be imported again.
        Price._load_quotes([{**same, "price": 1100}], ["listing_id"], "price")
        valuation.action_reverse()
        price.unlink()
        self.assertRecordValues(valuation.line_ids, [{"price": 1100, "price_date": self.day, "price_source": "excel"}])

    def test_posting_and_confirmation_modes(self):
        self.company_a.write({"investment_posting_mode": "draft", "investment_valuation_mode": "auto"})
        self._operation("buy", 100, 1000)
        self._set_price(1100)
        valuation = self._valuation(confirm=False)
        self.assertEqual((valuation.state, valuation.move_ids.state), ("confirmed", "draft"))
        with self.assertRaises(UserError):
            valuation.move_ids.with_user(self.accountant).button_cancel()
        valuation.action_reverse()
        self.assertEqual(valuation.move_ids.mapped("state"), ["cancel"])
        self._assert_books()
        self.assertEqual(self._valuation(6, confirm=False).state, "draft")

    def test_one_entry_per_journal(self):
        journal = self.env["account.journal"].create({
            "name": "Other", "code": "OTHR", "type": "general", "company_id": self.company_a.id})
        profile = self.profile_a.copy({"misc_journal_id": journal.id})
        other = self.instrument.copy()
        other.profile_id = profile
        for instrument in (self.instrument, other):
            self._operation("buy", 10, 100, instrument_id=instrument.id)
            self._set_price(110, instrument=instrument)
        valuation = self._valuation()
        self.assertEqual(valuation.move_ids.journal_id, journal | self.profile_a.misc_journal_id)
        self.assertEqual(valuation.result, 200)

    def test_same_value_leaves_no_entry(self):
        self._operation("buy", 100, 1000)
        self._set_price(1000)
        valuation = self._valuation()
        self.assertFalse(valuation.move_ids)
        self.assertEqual(self._pool(self.broker_account).last_valuation_id, valuation)
        valuation.action_reverse()
        self.assertFalse(self._pool(self.broker_account).last_valuation_id)
        # The cost rule stays fixed by the operations.
        self.assertTrue(self._pool(self.broker_account).last_operation_id)

    def test_lock_date(self):
        self._operation("buy", 100, 1000)
        self._set_price(1100)
        valuation = self._valuation(confirm=False)
        self.company_a.fiscalyear_lock_date = self.day
        with self.assertRaisesRegex(UserError, "locked period"), self.env.cr.savepoint():
            valuation.action_confirm()
        self.company_a.fiscalyear_lock_date = False
        valuation.action_confirm()
        self.company_a.fiscalyear_lock_date = self.day
        with self.assertRaisesRegex(UserError, "locked period"):
            valuation.action_reverse()

    def test_position_shows_the_book_value(self):
        self.instrument.cost_scope = "company"
        self._operation("buy", 3, 100)
        self._operation("transfer", 1, dest_account_id=self.bank_account.id)
        self._set_price(110.01, 1)
        self._valuation(1)

        def _values(days):
            self.env.flush_all()
            self.env.invalidate_all()
            return self.env["investment.position.report"].with_context(
                investment_position_date=fields.Date.to_string(self.day + timedelta(days=days))).search(
                    [("company_id", "=", self.company_a.id)]).sorted(
                        lambda line: line.account_id.id).mapped("book_value")
        self.assertEqual((_values(0), _values(1)), ([200, 100], [220.02, 110.01]))

    # ------------------------------------------------------------------
    # Rights
    # ------------------------------------------------------------------
    def test_attacks(self):
        self._operation("buy", 100, 1000)
        self._set_price(1100)
        valuation = self._valuation(confirm=False)
        Valuation = self.env["investment.valuation"]
        for user in (self.users["reader"], self.users["operator"], self.plain_user):
            for method in ("action_calculate", "action_confirm", "action_reverse"):
                with self.assertRaises(AccessError):
                    getattr(valuation.with_user(user), method)()
        mine = valuation.with_user(self.accountant)
        line = mine.line_ids
        for func in (
            lambda: mine.write({"state": "confirmed"}), lambda: mine.write({"is_calculated": False}),
            lambda: mine.write({"result": 5}), lambda: line.write({"new_value": 5}), lambda: line.write({"price_result": 5}),
            lambda: mine.write({"line_ids": [Command.delete(line.id)]}), lambda: mine.write({"line_ids": [Command.clear()]}),
            lambda: line.write({"valuation_id": mine.id}), line.unlink, lambda: line.copy(),
            lambda: line.create({"valuation_id": mine.id, "pool_id": line.pool_id.id, "result": 5}),
            lambda: Valuation.with_user(self.accountant).create({"state": "confirmed"}),
            lambda: Valuation.with_user(self.accountant).create({"line_ids": [Command.create({"pool_id": line.pool_id.id})]}),
            lambda: Valuation.with_user(self.accountant).create({"company_id": self.company_b.id}),
        ):
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                func()
        with self.assertRaises(UserError), self.env.cr.savepoint():
            mine.company_id = self.company_b
        # The context neither sets the state nor skips the checks.
        forged = Valuation.with_user(self.accountant).with_context(
            default_state="confirmed", default_name="X", default_is_calculated=True).create({})
        self.assertRecordValues(forged, [{"state": "draft", "name": False, "is_calculated": False}])
        mine.action_confirm()
        for func in (lambda: mine.write({"date": self.day}), mine.unlink, mine.action_confirm, mine.action_calculate,
                     lambda: line.write({"exclusion_reason": "x"})):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                func()
        move = mine.move_ids
        for func in (move.button_draft, move.button_cancel, move.unlink, move._reverse_moves,
                     lambda: move.write({"date": self.day + timedelta(days=1)}),
                     lambda: move.write({"investment_valuation_id": False}),
                     lambda: move.line_ids[0].write({"account_id": self.payable_account.id})):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                func()
        with self.assertRaises(AccessError):
            self.env["account.move"].with_user(self.accountant).create({
                "move_type": "entry", "investment_valuation_id": mine.id})
        self.assertRecordValues(mine, [{"confirmed_by_id": self.accountant.id, "state": "confirmed"}])

    def test_other_company(self):
        account = self._create_account(self.data_b, number="B-9")
        self._operation("buy", 5, 100, account_id=account.id, currency_id=self.company_b.currency_id.id)
        self._set_price(200)
        self.assertFalse(self._valuation(confirm=False).line_ids)
        valuation = self.env["investment.valuation"].create({"company_id": self.company_b.id, "date": self.day})
        valuation.action_calculate()
        self.assertEqual(len(valuation.line_ids), 1)
        for record in (valuation, valuation.line_ids):
            with self.assertRaises(AccessError):
                record.with_user(self.accountant).with_context(allowed_company_ids=self.company_a.ids).read(["company_id"])
