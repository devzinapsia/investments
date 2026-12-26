from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.service.model import call_kw
from odoo.tests import tagged

from .common import InvestmentCommon


@tagged("post_install", "-at_install")
class TestPositionValue(InvestmentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()

    def _report(self, days=0, currency="company", **context):
        self.env.flush_all()
        self.env.invalidate_all()
        return self.env["investment.position.report"].with_context(
            investment_position_date=fields.Date.to_string(self.day + timedelta(days=days)),
            investment_position_currency=currency, allowed_company_ids=self.company_a.ids, **context)

    def _lines(self, days=0, currency="company", domain=()):
        return self._report(days, currency).search([("company_id", "=", self.company_a.id), *domain]).sorted(
            lambda line: (line.account_id.id, line.instrument_id.id))

    def _rate(self, rate, days=0, rate_type="mep"):
        self.env["investment.fx.rate"].create({
            "company_id": self.company_a.id, "rate_type": rate_type, "rate": rate, "date": self.day + timedelta(days=days)})

    def _missing(self, days=0, currency="company"):
        action = self._report(days, currency).with_user(self.users["reader"]).action_open_position()
        if action["type"] == "ir.actions.act_window":
            return ""
        self.assertEqual(action["params"]["next"]["context"]["investment_position_currency"], currency)
        return action["params"]["message"]

    def test_e2_01_market_value(self):
        self._operation("buy", 100, 1000)
        price = self._set_price(1100)
        moves = self.env["account.move"].search_count([])
        self.assertRecordValues(self._lines(), [{
            "cost": 100000, "cost_display": 100000, "market_value": 110000, "gain": 10000, "return_percent": 10,
            "portfolio_percent": 100, "price_id": price.id, "price": 1100, "price_date": self.day, "price_source": "manual",
            "has_market_value": True, "has_cost": True, "has_gain": True, "has_portfolio_percent": True,
            "display_currency_id": self.company_a.currency_id.id,
        }])
        self.assertEqual(self.env["account.move"].search_count([]), moves)
        self.assertFalse(self._missing())

    def test_e2_06_empty_without_a_valid_price(self):
        self._operation("buy", 100, 1000)
        empty = {"has_market_value": False, "has_gain": False, "has_portfolio_percent": False, "price_id": False,
                 "has_cost": True, "cost_display": 100000}
        self.assertRecordValues(self._lines(), [empty])
        self.assertIn("SHRD", self._missing())
        self._set_price(1100)
        self.assertTrue(self._lines(5).has_market_value)
        self.assertRecordValues(self._lines(6), [empty])
        self.assertIn("SHRD", self._missing(6))

    def test_totals_are_empty_if_a_line_is(self):
        other = self.instrument.copy({"ticker": "OTHER"})
        self._operation("buy", 100, 1000)
        self._operation("buy", 10, 100, instrument_id=other.id)
        self._set_price(1100)
        names = ["cost_display:sum", "market_value:sum", "gain:sum", "return_percent:sum", "portfolio_percent:sum"]
        domain = [("company_id", "=", self.company_a.id)]
        [totals] = self._report()._read_group(domain, aggregates=names)
        self.assertEqual((totals[0], *map(bool, totals[1:])), (101000, False, False, False, False))
        groups = self._report().with_user(self.users["reader"]).web_read_group([], ["instrument_id"], names)["groups"]
        self.assertEqual({group["market_value:sum"] or None for group in groups}, {110000, None})
        self.assertIn("OTHER", self._missing())
        self.assertNotIn("SHRD", self._missing())
        self._set_price(200, instrument=other)
        [totals] = self._report()._read_group(domain, aggregates=names)
        self.assertEqual([round(total, 2) for total in totals], [101000, 112000, 11000, 10.89, 100])

    def test_foreign_price_and_price_base(self):
        """The price in other currency goes through its official rate."""
        instrument = self.env["investment.instrument"].create({
            "name": "Foreign", "ticker": "FRG", "type_id": self.type_test.id, "currency_id": self.foreign.id, "price_base": 100})
        self._operation("buy", 1000, 50, instrument_id=instrument.id, **self._foreign(1000))
        self._set_price(60, instrument=instrument)
        self.env["res.currency.rate"].search([("currency_id", "=", self.foreign.id)]).unlink()
        self.assertFalse(self._lines().has_market_value)
        self.assertIn(self.foreign.name, self._missing())
        self.env["res.currency.rate"].create({
            "currency_id": self.foreign.id, "company_id": self.company_a.id, "name": self.day, "rate": 0.0005})
        self.assertRecordValues(self._lines(), [{"cost": 500000, "market_value": 1200000}])

    def test_e2_12_mep(self):
        self._operation("buy", 100, 1000)
        self._rate(1000)
        self._rate(1200, 10)
        self._set_price(1500, 10)
        self.assertRecordValues(self._lines(10, "mep"), [{
            "cost_display": 100, "market_value": 125, "gain": 25, "return_percent": 25, "unit_cost": 1, "cost": 100000,
            "display_currency_id": self.env.ref("base.USD").id,
        }])
        self.assertFalse(self._missing(10, "mep"))
        # The CCL is never replaced by other dollar.
        self.assertRecordValues(self._lines(10, "ccl"), [{"has_cost": False, "has_market_value": False, "has_gain": False}])
        message = self._missing(10, "ccl")
        self.assertIn("no valid rate of the dollar", message)
        self.assertIn("purchase date: SHRD", message)

    def test_dollar_cost_without_the_rate_of_a_purchase(self):
        self._operation("buy", 100, 1000)
        self._operation("buy", 100, 1000, days=20)
        self._rate(1000, 20)
        self.assertFalse(self._lines(20, "mep").has_cost)
        # Once sold out, it starts again.
        self._operation("sell", 200, 1000, days=20)
        self._operation("buy", 10, 1000, days=21)
        self.assertRecordValues(self._lines(21, "mep"), [{"has_cost": True, "cost_display": 10}])

    def test_dollar_cost_by_method(self):
        for days, rate in ((0, 1000), (10, 2000), (20, 4000)):
            self._rate(rate, days)
        for method, scope, expected in (
            # 100 at USD 1 and 100 at USD 1.5: 50 units of 1.25 are left in
            # the origin, and the ones moved keep their cost.
            ("average", "account", [125, 62.5]), ("average", "company", [125, 62.5]),
            # The oldest 50 are sold and the next 50 are moved.
            ("fifo", "account", [150, 50]), ("fifo", "company", [133.33, 66.67]),
        ):
            with self.subTest(method=method, scope=scope):
                instrument = self.instrument.copy()
                instrument.write({"cost_method": method, "cost_scope": scope})
                vals = {"instrument_id": instrument.id}
                domain = [("instrument_id", "=", instrument.id)]
                self._operation("buy", 100, 1000, **vals)
                self._operation("buy", 100, 3000, days=10, **vals)
                self._operation("sell", 50, 3000, days=20, **vals)
                before = self._lines(10, "mep", domain).mapped("cost_display")
                self._operation("transfer", 50, days=20, dest_account_id=self.bank_account.id, **vals)
                self.assertEqual(self._lines(20, "mep", domain).mapped("cost_display"), expected)
                last = self._operation("sell", 50, 3000, days=21, account_id=self.bank_account.id, **vals)
                self.assertEqual(self._lines(20, "mep", domain).mapped("cost_display"), expected)
                self.assertEqual(self._lines(10, "mep", domain).mapped("cost_display"), before)
                self.assertEqual(before, [250])
                last.action_cancel()
                self.assertEqual(self._lines(21, "mep", domain).mapped("cost_display"), expected)

    def test_dollar_cost_of_an_opening_balance(self):
        """At the rate of the original purchase, not of the cut-off date."""
        self._rate(500, -30)
        self._rate(1000)
        for method in ("average", "fifo"):
            instrument = self.instrument.copy()
            instrument.cost_method = method
            self._operation("opening", 10, 100, instrument_id=instrument.id, acquisition_date=self.day - timedelta(days=30))
            self.assertEqual(self._lines(0, "mep", [("instrument_id", "=", instrument.id)]).cost_display, 2)

    def test_currency_selector(self):
        self._operation("buy", 100, 1000)
        Report = self._report(0, "mep").with_user(self.users["reader"])
        action = Report.action_open_position()["params"]["next"]
        self.assertIn("MEP", action["name"])
        self.assertEqual(action["context"], {
            "investment_position_date": fields.Date.to_string(self.day), "investment_position_currency": "mep"})
        self.assertEqual(action["target"], "main")
        # The buttons of the list also send the selected lines.
        self.assertEqual(call_kw(Report, "action_open_position", [[]], {"context": Report.env.context})["params"]["next"], action)
        with self.assertRaisesRegex(UserError, "not valid"):
            self._report(0, "blue").search([])
        with self.assertRaises(AccessError):
            Report.with_user(self.plain_user).action_open_position()
        wizard = self.env["investment.position.date"].with_user(self.users["reader"]).create({
            "date": self.day, "currency": "ccl"})
        self.assertEqual(wizard.action_open_position()["params"]["next"]["context"]["investment_position_currency"], "ccl")
        menu = self.env.ref("investment_portfolio.action_investment_position_open")
        action = menu.with_user(self.users["reader"]).with_context(investment_position_currency="mep").run()
        action = action.get("params", {}).get("next", action)
        self.assertEqual(action["context"], {"investment_position_date": False, "investment_position_currency": "company"})
        with self.assertRaises(AccessError):
            menu.with_user(self.plain_user).run()

    def test_missing_of_other_company(self):
        instrument = self.env["investment.instrument"].create({
            "name": "Of B", "ticker": "ONLYB", "type_id": self.type_test.id, "company_id": self.company_b.id})
        account = self._create_account(self.data_b, number="B-9")
        self._operation("buy", 5, 100, account_id=account.id, currency_id=self.company_b.currency_id.id,
                        instrument_id=instrument.id)
        self.assertFalse(self._missing())
