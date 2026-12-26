from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import InvestmentCommon


@tagged("post_install", "-at_install")
class TestPosition(InvestmentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()
        cls.bank = cls.env["res.partner"].create({"name": "Test bank"})
        cls.bank_account.unlink()
        cls.bank_account = cls._create_account(name="Bank account", number="B-2", partner_id=cls.bank.id)

    def _position(self, days=None, domain=(), currency="company"):
        self.env.flush_all()
        self.env.invalidate_all()
        Report = self.env["investment.position.report"].with_context(investment_position_currency=currency)
        if days is not None:
            Report = Report.with_context(investment_position_date=fields.Date.to_string(self.day + timedelta(days=days)))
        return Report.search([("company_id", "=", self.company_a.id), *domain]).sorted(
            lambda line: (line.account_id.id, line.instrument_id.id))

    def _totals(self, groupby, days=None):
        report = self._position(days)
        return report._read_group(
            [("company_id", "=", self.company_a.id)], [groupby],
            ["quantity:sum", "unit_cost:sum", "cost:sum", "portfolio_percent:sum"])

    def _assert_position(self):
        """View = pools, in quantity, cost and original currency."""
        for pool in self.env["investment.cost.pool"].search([("company_id", "=", self.company_a.id)]):
            lines = self._position(domain=[("pool_id", "=", pool.id)])
            self.assertAlmostEqual(sum(lines.mapped("quantity")), pool.quantity, 6)
            self.assertAlmostEqual(sum(lines.mapped("cost")), pool.cost, 2)
            self.assertEqual(lines.currency_id, pool.currency_id)
            self.assertAlmostEqual(sum(lines.mapped("amount_currency")), pool.amount_currency, 2)
            for line in lines:
                self.assertAlmostEqual(line.quantity, pool._get_available_quantity(
                    self.company_a, line.instrument_id, line.account_id), 6)
        self._assert_books()

    def _two_institutions(self):
        self._operation("buy", 100, 1000)
        self._operation("buy", 100, 1200, account_id=self.bank_account.id)

    def test_uat_06_two_institutions(self):
        self._two_institutions()
        self.assertRecordValues(self._position(), [
            {"partner_id": self.broker.id, "quantity": 100, "unit_cost": 1000, "cost": 100000},
            {"partner_id": self.bank.id, "quantity": 100, "unit_cost": 1200, "cost": 120000},
        ])
        self._set_price(1100)
        lines = self._position(0)
        self.assertEqual(lines.mapped("portfolio_percent"), [50, 50])
        self.assertEqual(lines.mapped("gain"), [10000, -10000])
        [(instrument, quantity, unit_cost, cost, percent)] = self._totals("instrument_id", 0)
        self.assertEqual((instrument, quantity, unit_cost, cost), (self.instrument, 200, 1100, 220000))
        self.assertAlmostEqual(percent, 100)
        self.assertEqual({partner: cost for partner, _q, _u, cost, _p in self._totals("partner_id")},
                         {self.broker: 100000, self.bank: 120000})
        self._assert_position()

    def test_unified_cost(self):
        self.company_a.investment_cost_scope = "company"
        self._two_institutions()
        self.assertRecordValues(self._position(), [
            {"quantity": 100, "cost": 110000, "cost_scope": "company"}, {"quantity": 100, "cost": 110000, "cost_scope": "company"}])
        self._operation("sell", 50, 1500, days=1)
        self.assertRecordValues(self._position(), [
            {"quantity": 50, "cost": 55000}, {"quantity": 100, "cost": 110000}])
        # The whole holding of one account: its movements still carry cost.
        self._operation("sell", 50, 1500, days=2)
        self.assertRecordValues(self._position(), [{"quantity": 100, "cost": 110000}])
        self._assert_position()

    def test_unified_cost_cents(self):
        """100.00 between three accounts: one line takes the cent."""
        self.company_a.investment_cost_scope = "company"
        third = self._create_account(name="Third", number="B-3")
        self._operation("buy", 3, 33.333333, **self._foreign(1.0))
        for account in (self.bank_account, third):
            self._operation("transfer", 1, days=1, dest_account_id=account.id)
        self._set_price(10)
        lines = self._position()
        self.assertEqual(sorted(round(cost, 2) for cost in lines.mapped("cost")), [33.33, 33.33, 33.34])
        self.assertAlmostEqual(sum(lines.mapped("amount_currency")), 100)
        self.assertAlmostEqual(sum(self._position(0).mapped("portfolio_percent")), 100)
        self._assert_position()

    def test_past_dates(self):
        for method in ("average", "fifo"):
            for scope in ("account", "company"):
                with self.subTest(method=method, scope=scope):
                    instrument = self.instrument.copy()
                    instrument.write({"cost_method": method, "cost_scope": scope})
                    vals, history = {"instrument_id": instrument.id}, {}
                    domain = [("instrument_id", "=", instrument.id)]
                    for day, (operation_type, quantity, price, extra) in enumerate((
                        ("buy", 7, 33.33, self._foreign(1000)),
                        ("buy", 5, 41.17, self._foreign(1100)),
                        ("transfer", 12, 0, {"dest_account_id": self.bank_account.id}),
                        ("transfer", 5, 0, {"account_id": self.bank_account.id, "dest_account_id": self.broker_account.id}),
                        ("sell", 3, 50, self._foreign(1200)),
                        ("buy", 4, 50000, {}),
                        ("sell", 6, 60, self._foreign(1300)),
                        ("sell", 7, 60, {"account_id": self.bank_account.id, **self._foreign(1300)}),
                        ("buy", 2, 70, self._foreign(1300)),
                    )):
                        self._operation(operation_type, quantity, price, days=day, **vals, **extra)
                        self._assert_position()
                        history[day] = self._position(domain=domain).read(
                            ["account_id", "quantity", "cost", "currency_id", "amount_currency"])
                    # What the view said that day is what it says now of that day.
                    for day, values in history.items():
                        self.assertEqual(self._position(day, domain).read(
                            ["account_id", "quantity", "cost", "currency_id", "amount_currency"]), values, day)
                    self.assertFalse(self._position(-1, domain))
                    self.assertFalse(self._position(7, domain))

    def test_cancelled_operations_never_appear(self):
        self._operation("buy", 10, 100)
        before = self._position(5).read(["quantity", "cost"])
        self._operation("sell", 4, 100, days=1).action_cancel()
        self.assertEqual(self._position(5).read(["quantity", "cost"]), before)
        self._assert_position()
        self._operation("buy", 1, 1, instrument_id=self.instrument.copy().id).action_cancel()
        self.assertEqual(len(self._position()), 1)

    def test_totals_of_different_instruments(self):
        other = self.instrument.copy()
        self._operation("buy", 10, 100)
        self._operation("buy", 30, 100, instrument_id=other.id)
        self._set_price(100)
        [(_partner, _quantity, _unit_cost, _cost, percent)] = self._totals("partner_id", 0)
        self.assertFalse(percent, "one of the prices is missing")
        self._set_price(100, instrument=other)
        [(_partner, quantity, unit_cost, cost, percent)] = self._totals("partner_id", 0)
        self.assertFalse(quantity or unit_cost)
        self.assertEqual((cost, round(percent, 2)), (4000, 100))
        # The percentage is over the whole portfolio, also with filters.
        self.assertAlmostEqual(self._position(0, [("instrument_id", "=", other.id)]).portfolio_percent, 75)

    def test_two_companies(self):
        self._operation("buy", 10, 100)
        account_b = self._create_account(self.data_b, number="B-9")
        self._operation("buy", 5, 100, account_id=account_b.id, currency_id=self.company_b.currency_id.id)
        Report = self.env["investment.position.report"]
        domain = [("company_id", "in", (self.company_a | self.company_b).ids)]
        self.env.flush_all()
        self._set_price(100)
        Report = Report.with_context(investment_position_date=fields.Date.to_string(self.day))
        self.assertEqual(Report.search(domain).mapped("portfolio_percent"), [100, 100])
        [(percent,)] = Report._read_group(domain, aggregates=["portfolio_percent:sum"])
        self.assertFalse(percent)
        reader = Report.with_user(self.users["reader"]).with_context(allowed_company_ids=self.company_a.ids)
        self.assertEqual(reader.search([]).company_id, self.company_a)

    def test_web_client_totals(self):
        """The list of the web client groups with this method."""
        self._two_institutions()
        self.env.flush_all()
        groups = self.env["investment.position.report"].with_user(self.users["reader"]).with_context(
            allowed_company_ids=self.company_a.ids).web_read_group(
            [], ["partner_id"], ["quantity:sum", "unit_cost:sum", "cost:sum", "portfolio_percent:sum"])["groups"]
        self.assertEqual({group["cost:sum"] for group in groups}, {100000, 120000})

    def test_wizard_and_detail(self):
        self._operation("buy", 10, 100)
        self._operation("transfer", 4, days=1, dest_account_id=self.bank_account.id)
        self._operation("sell", 1, 100, days=2, account_id=self.bank_account.id)
        Wizard = self.env["investment.position.date"].with_user(self.users["reader"]).with_context(
            allowed_company_ids=self.company_a.ids)
        action = Wizard.create({"date": self.day + timedelta(days=1)}).action_open_position()["params"]["next"]
        self.env.flush_all()
        lines = self.env[action["res_model"]].with_context(**action["context"]).search(
            [("account_id", "=", self.bank_account.id)])
        self.assertRecordValues(lines, [{"quantity": 4, "position_date": self.day + timedelta(days=1)}])
        detail = lines.action_open_operations()
        self.assertEqual(
            self.env["investment.operation"].search(detail["domain"]).mapped("operation_type"), ["transfer"])
        with self.assertRaises(UserError):
            Wizard.create({"date": fields.Date.today() + timedelta(days=2)}).action_open_position()

    def test_instrument_shows_the_rule_in_use(self):
        self._operation("buy", 10, 100)
        self.instrument.write({"cost_method": "fifo", "cost_scope": "company"})
        self.env.invalidate_all()
        self.assertRecordValues(self.instrument, [{
            "effective_cost_method": "average", "cost_method_source": "operations",
            "effective_cost_scope": "account", "cost_scope_source": "operations",
        }])
        other = self.instrument.copy()
        other.cost_method = "fifo"
        self.assertRecordValues(other, [{"effective_cost_method": "fifo", "cost_method_source": "instrument"}])

    def test_e1_16_position_with_draft_documents(self):
        self.company_a.investment_posting_mode = "draft"
        buy = self._operation("buy", 10, 100)
        self.assertEqual(buy.asset_move_id.state, "draft")
        self.assertRecordValues(self._position(), [{"quantity": 10, "cost": 1000}])

    def test_bills_by_operation(self):
        buy = self._operation("buy", 10, 100)
        action = self.env.ref("account.action_move_in_invoice_type").sudo()
        accountant = self.users["accountant"]
        Move = self.env["account.move"].with_user(accountant)
        views = Move.get_views([(action.view_id.id, "list"), (action.search_view_id.id, "search")])["views"]
        self.assertIn("investment_operation_id", views["list"]["arch"])
        self.assertIn("group_investment_operation", views["search"]["arch"])
        self.assertEqual(Move.search([("investment_operation_id", "=", buy.id)]), buy.asset_move_id)
