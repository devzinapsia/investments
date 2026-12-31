from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.fields import Command
from odoo.tests import Form, tagged

from .common import InvestmentCommon


@tagged("post_install", "-at_install")
class TestEvents(InvestmentCommon):
    """Dividends and splits."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()

    def _split(self, new, old, days=0, user=None, confirm=True, **vals):
        split = self.env["investment.operation"].with_user(user or self.users["accountant"]).create({
            "operation_type": "split", "instrument_id": self.instrument.id, "ratio_new": new, "ratio_old": old,
            "trade_date": self.day + timedelta(days=days), **vals})
        if confirm:
            split.action_confirm()
        return split

    def _state(self):
        self.env.flush_all()
        self.env.invalidate_all()
        return (
            self.env["investment.cost.pool"].search([]).read(
                ["quantity", "cost", "adjustment", "currency_id", "amount_currency", "last_operation_id"]),
            self.env["investment.lot"].search([]).read(["remaining_quantity", "remaining_cost", "remaining_adjustment"]))

    def _position(self, days, currency="company"):
        self.env.flush_all()
        self.env.invalidate_all()
        return self.env["investment.position.report"].with_context(
            investment_position_date=fields.Date.to_string(self.day + timedelta(days=days)),
            investment_position_currency=currency,
        ).search([("company_id", "=", self.company_a.id)]).sorted(lambda line: line.account_id.id)

    # ------------------------------------------------------------------
    # Splits
    # ------------------------------------------------------------------
    def test_e2_08_split(self):
        self._operation("buy", 100, 1000)
        moves = self.env["account.move"].search_count([])
        split = self._split(2, 1, days=1)
        self.assertRecordValues(split, [{
            "state": "confirmed", "company_id": self.company_a.id, "account_id": False, "document_count": 0}])
        self.assertRecordValues(self._pool(self.broker_account), [{"quantity": 200, "cost": 100000}])
        self.assertEqual(self.env["account.move"].search_count([]), moves)
        self.assertRecordValues(self._position(1), [{"quantity": 200, "unit_cost": 500}])
        self.assertRecordValues(self._position(0), [{"quantity": 100, "unit_cost": 1000}])
        self._assert_books()
        self.assertRecordValues(self._operation("sell", 50, 600, days=2), [{"cost_amount": 25000, "sale_result": 5000}])
        self._assert_books()

    def test_e2_09_price_before_the_split(self):
        self._operation("buy", 100, 1000)
        self._set_price(1000)
        split = self._split(2, 1, days=1)
        self.assertTrue(self._position(0).has_market_value)
        self.assertFalse(self._position(1).has_market_value)
        valuation = self.env["investment.valuation"].create({"date": self.day + timedelta(days=1)})
        valuation.action_calculate()
        self.assertEqual(valuation.missing_count, 1)
        self._set_price(510, 1)
        self.assertEqual(self._position(1).market_value, 102000)
        valuation.action_calculate()
        valuation.action_confirm()
        self.assertEqual(valuation.result, 2000)
        self._assert_books()
        with self.assertRaises(UserError), self.env.cr.savepoint():
            split.action_cancel()
        valuation.action_reverse()
        split.action_cancel()
        self.assertFalse(self._pool(self.broker_account).quantity - 100)

    def test_split_of_every_account_and_lot(self):
        for method in ("average", "fifo"):
            for scope in ("account", "company"):
                for new, old in ((2, 1), (11, 10), (1, 3)):
                    with self.subTest(method=method, scope=scope, new=new), self.env.cr.savepoint() as savepoint:
                        self.instrument.write({"cost_method": method, "cost_scope": scope})
                        self.env["investment.fx.rate"].create([
                            {"company_id": self.company_a.id, "rate_type": "mep", "date": self.day + timedelta(days=days),
                             "rate": rate} for days, rate in ((0, 1000), (1, 1300))])
                        self._operation("buy", 7, 33.33, **self._foreign(1000))
                        self._operation("buy", 5, 41.17, days=1, **self._foreign(1100))
                        self._operation("transfer", 4, days=1, dest_account_id=self.bank_account.id)
                        self._set_price(50000, 1)
                        valuation = self.env["investment.valuation"].create({"date": self.day + timedelta(days=1)})
                        valuation.action_calculate()
                        valuation.action_confirm()
                        before = self._state()
                        dollars = self._position(1, "mep").mapped("cost_display")
                        self.assertTrue(all(dollars))
                        split = self._split(new, old, days=2)
                        self.assertEqual(self._position(2, "mep").mapped("cost_display"), dollars)
                        position = self._position(2)
                        self.assertEqual(
                            [round(line.quantity, 6) for line in position], [round(8 * new / old, 6), round(4 * new / old, 6)])
                        self.assertEqual(set(position.currency_id), {self.foreign})
                        self._assert_books()
                        self.assertIn(split, self.env["investment.operation"].search(
                            position[0].action_open_operations()["domain"]))
                        split.action_cancel()
                        after = self._state()
                        self.assertEqual(after, before)
                        self._assert_books()
                        # And after another one, everything can be sold.
                        self._split(new, old, days=2)
                        for account, line in zip((self.broker_account, self.bank_account), self._position(2)):
                            self._operation("sell", line.quantity, 40, days=3, account_id=account.id)
                        self.assertEqual(set(self.env["investment.cost.pool"].search([]).mapped("book_value")), {0})
                        self.assertEqual(set(self.env["investment.cost.pool"].search([]).mapped("quantity")), {0})
                        self._assert_books()
                        savepoint.rollback()

    def test_split_only_of_the_company(self):
        self._operation("buy", 100, 1000)
        account = self._create_account(self.data_b, number="B-9")
        self._operation("buy", 5, 100, account_id=account.id, currency_id=self.company_b.currency_id.id)
        split = self._split(2, 1, days=1)
        pools = self.env["investment.cost.pool"].search([], order="company_id")
        self.assertEqual({pool.company_id: pool.quantity for pool in pools}, {self.company_a: 200, self.company_b: 5})
        # The other company does not block it, a new account of this one does.
        self._operation("buy", 5, 100, days=2, account_id=account.id, currency_id=self.company_b.currency_id.id)
        later = self._operation("buy", 5, 100, days=2, account_id=self.bank_account.id)
        with self.assertRaisesRegex(UserError, "not the last operation"), self.env.cr.savepoint():
            split.action_cancel()
        later.action_cancel()
        split.action_cancel()

    def test_split_rules(self):
        with self.assertRaisesRegex(UserError, "no holding"), self.env.cr.savepoint():
            self._split(2, 1)
        self._operation("buy", 100, 1000, days=5)
        with self.assertRaisesRegex(UserError, "already has an operation"), self.env.cr.savepoint():
            self._split(2, 1, days=4)
        for new, old in ((1, 1), (0, 1), (2, 0), (-2, 1)):
            with self.assertRaisesRegex(UserError, "new units"), self.env.cr.savepoint():
                self._split(new, old, days=6)
        for vals in ({"quantity": 5}, {"account_id": self.broker_account.id}):
            with self.assertRaisesRegex(UserError, "every account"), self.env.cr.savepoint():
                self._split(2, 1, days=6, **vals)
        for user in ("reader", "operator"):
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                self._split(2, 1, days=6, user=self.users[user])
        mine = self._operation("buy", 1, 1, days=6, confirm=False).with_user(self.users["operator"])
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            mine.write({"operation_type": "split", "account_id": False})
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            self._split(2, 1, days=6, company_id=self.company_b.id)
        Operation = self.env["investment.operation"].with_user(self.users["accountant"])
        # The context cannot set the company either, even for a user of both.
        for user in (self.users["accountant"], self.env.user):
            forged = Operation.with_user(user).with_context(
                default_company_id=self.company_b.id, allowed_company_ids=self.company_a.ids,
            ).create({"operation_type": "split", "instrument_id": self.instrument.id, "ratio_new": 2})
            self.assertEqual(forged.company_id, self.company_a)

    # ------------------------------------------------------------------
    # Dividends
    # ------------------------------------------------------------------
    def _dividend(self, quantity, amount, days=0, **vals):
        return self._operation("dividend", quantity, amount, days=days, **vals)

    def test_e2_10_dividend(self):
        self._operation("buy", 100, 1000)
        income = self.env["account.account"].create({
            "name": "Dividends", "code": "TDIV1", "account_type": "income_other"})
        self.profile_a.dividend_income_account_id = income
        dividend = self._dividend(100, 50, days=1)
        move = dividend.asset_move_id
        self.assertRecordValues(move, [{
            "move_type": "in_refund", "amount_total": 5000, "partner_id": self.broker.id, "state": "posted",
            "investment_role": "dividend", "date": self.day + timedelta(days=1),
        }])
        self.assertEqual({line.account_id: line.balance for line in move.line_ids}, {income: -5000, self.payable_account: 5000})
        self.assertRecordValues(self._pool(self.broker_account), [{"quantity": 100, "cost": 100000}])
        self.assertTrue(dividend.can_register_payment)
        self._assert_books()
        # The holding goes on: neither the dividend blocks it nor the opposite.
        self._operation("sell", 100, 1000, days=2)
        dividend.action_cancel()
        self.assertEqual((dividend.state, move.amount_residual), ("cancelled", 0))
        self._assert_books()

    def test_dividend_with_withholdings(self):
        self._operation("buy", 100, 1000)
        dividend = self._dividend(100, 50, days=1, **self._charges(350, tax_ids=[Command.clear()]))
        self.assertRecordValues(dividend, [{"gross_amount": 5000, "charges_amount": 350, "total_amount": 4650}])
        self.assertEqual(dividend.charge_move_id.amount_total, 350)
        in_dollars = self._dividend(100, 0.5, days=1, **self._foreign(1000))
        self.assertRecordValues(in_dollars.asset_move_id, [{"amount_total": 50, "amount_total_signed": 50000}])
        self._assert_books()

    def _withholding(self, account_type="asset_current"):
        account = self.env["account.account"].create({
            "name": "Withholdings", "code": "TWHL1", "account_type": account_type})
        # The product keeps its default purchase tax: a withholding never uses it.
        product = self._new_service(
            account, is_investment_withholding=True, company_id=self.company_a.id,
            supplier_taxes_id=[Command.set(self.charge_product.supplier_taxes_id.ids)])
        self.assertTrue(product.supplier_taxes_id)
        self.profile_a.charge_product_ids += product
        return account, Command.create({"product_id": product.id, "amount": 100})

    def test_withholdings_have_their_own_document(self):
        account, withheld = self._withholding()
        self._operation("buy", 100, 1000)
        commission = self._charges(10)["charge_ids"]
        dividend = self._dividend(100, 10, days=1, charge_ids=[*commission, withheld])
        self.assertRecordValues(dividend, [{"gross_amount": 1000, "charges_amount": 110, "tax_amount": 2.1, "total_amount": 887.9}])
        move = dividend.withholding_move_id
        self.assertRecordValues(move, [{
            "move_type": "in_invoice", "state": "posted", "amount_total": 100, "amount_tax": 0, "date": dividend.trade_date,
            "investment_role": "withholding", "journal_id": self.profile_a.asset_journal_id.id}])
        self.assertEqual({line.account_id: line.balance for line in move.line_ids}, {account: 100, self.payable_account: -100})
        self.assertEqual(dividend.charge_move_id.amount_total, 12.1)
        self.assertEqual(dividend._get_payable_moves(), dividend.asset_move_id | dividend.charge_move_id | move)
        with self.assertRaisesRegex(UserError, "belongs to an investment operation"), self.env.cr.savepoint():
            move.with_user(self.users["accountant"]).with_context(
                allowed_company_ids=self.company_a.ids).button_cancel()
        dividend.action_cancel()
        self.assertEqual((move.amount_residual, len(move.reversal_move_ids)), (0, 1))
        self.assertEqual(sum(self.env["account.move.line"].search([("account_id", "=", account.id)]).mapped("balance")), 0)
        self._assert_books()

    def test_withholding_journal(self):
        withheld = self._withholding()[1]
        self._operation("buy", 100, 1000)
        journal = self.profile_a.misc_journal_id.create({"name": "Withholdings", "type": "purchase", "code": "TWHJ"})
        if "l10n_latam_use_documents" in journal._fields:
            journal.l10n_latam_use_documents = False
        self.company_a.investment_withholding_journal_id = journal
        # Also when the institution bills its commissions apart.
        self.broker_account.charges_mode = "external"
        dividend = self._dividend(100, 10, days=1, charge_ids=[*self._charges(10)["charge_ids"], withheld])
        self.assertEqual(dividend.withholding_move_id.journal_id, journal)
        self.assertFalse(dividend.charge_move_id)
        self.company_a.investment_posting_mode = "draft"
        draft = self._dividend(100, 10, days=2, charge_ids=[withheld])
        self.assertEqual(draft.withholding_move_id.state, "draft")

    def test_withholdings_are_not_accepted_everywhere(self):
        withheld = self._withholding()[1]
        with self.assertRaisesRegex(UserError, "a purchase has none"), self.env.cr.savepoint():
            self._operation("buy", 100, 1000, charge_ids=[withheld])
        self._operation("buy", 100, 1000)
        dividend = self._dividend(100, 10, days=1, charge_ids=[withheld], confirm=False)
        self.assertFalse(dividend.charge_ids.tax_ids)
        dividend.charge_ids.tax_ids = self.charge_product.supplier_taxes_id
        with self.assertRaisesRegex(UserError, "have no taxes"):
            dividend.action_confirm()

    def test_dividend_controls_the_record_date(self):
        self._operation("buy", 100, 1000)
        self._operation("sell", 40, 1000, days=2)
        with self.assertRaisesRegex(UserError, "record date"), self.env.cr.savepoint():
            self._dividend(100, 50, days=3)
        with self.assertRaisesRegex(UserError, "record date"), self.env.cr.savepoint():
            self._dividend(10, 50, days=3, record_date=self.day + timedelta(days=4))
        self._dividend(100, 50, days=3, record_date=self.day + timedelta(days=1))
        with Form(self.env["investment.operation"].with_context(default_operation_type="dividend")) as form:
            form.account_id = self.broker_account
            form.instrument_id = self.instrument
            form.trade_date = self.day + timedelta(days=3)
            self.assertEqual(form.quantity, 60)
            form.record_date = self.day + timedelta(days=1)
            self.assertEqual(form.quantity, 100)
            form.price = 2
            self.assertEqual(form.gross_amount, 200)

    def test_split_form(self):
        self._operation("buy", 100, 1000)
        with Form(self.env["investment.operation"].with_context(default_operation_type="split")) as form:
            form.instrument_id = self.instrument
            form.ratio_new = 2
        form.record.trade_date = self.day
        form.record.action_confirm()
        self.assertEqual(self._pool(self.broker_account).quantity, 200)
