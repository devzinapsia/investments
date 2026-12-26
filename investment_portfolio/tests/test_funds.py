from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .common import InvestmentCommon


@tagged("post_install", "-at_install")
class TestFunds(InvestmentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()
        cls.type_fund = cls.env.ref("investment_portfolio.instrument_type_fund")
        cls.type_fund.with_company(cls.company_a).product_id = cls.asset_products[cls.company_a]
        cls.fund = cls.env["investment.instrument"].create({"name": "Test fund", "type_id": cls.type_fund.id})

    def _fund(self, operation_type, units, price=0.0, **vals):
        return self._operation(operation_type, units, price, instrument_id=self.fund.id, **vals)

    def test_e2_07_uat_05_subscription(self):
        self.assertEqual((self.fund.price_base, self.fund.listing_ids.code), (1000, "TEST FUND"))
        operation = self._fund("buy", 50000, 2500)
        self.assertRecordValues(operation, [{"gross_amount": 125000, "cost_amount": 125000}])
        self.assertRecordValues(operation.asset_move_id, [{
            "move_type": "in_invoice", "amount_total": 125000, "partner_id": self.broker.id}])
        self._set_price(2600, instrument=self.fund)
        valuation = self.env["investment.valuation"].create({"date": self.day})
        valuation.action_calculate()
        valuation.action_confirm()
        self.assertEqual(valuation.result, 5000)
        redemption = self._fund("sell", 20000, exact_amount=52500, days=1)
        self.assertRecordValues(redemption, [{"gross_amount": 52500, "sale_result": 500, "original_result": 2500}])
        self.assertEqual(redemption.asset_move_id.move_type, "in_refund")
        self._assert_books()

    def test_exact_amount(self):
        """The amount of the institution is the one of the bill, to the cent."""
        operation = self._fund("buy", 40321.123456, 2480.123, exact_amount=100001.37)
        self.assertRecordValues(operation, [{"gross_amount": 100001.37, "cost_amount": 100001.37, "price": 2480.123}])
        self.assertEqual(operation.asset_move_id.amount_total, 100001.37)
        self._assert_books()
        without_price = self._fund("buy", 1000, exact_amount=2500)
        self.assertEqual(without_price.price, 2500)
        for vals in ({"price": 2490}, {"price": 2510}, {"price": 2.5}):
            with self.assertRaisesRegex(UserError, "do not match"):
                self._fund("buy", 1000, exact_amount=2500, **vals)
        with self.assertRaisesRegex(UserError, "Only subscriptions"):
            self._operation("buy", 10, 100, exact_amount=1000)
        with self.assertRaises(UserError):
            self._fund("buy", 10, 100, exact_amount=-1000)

    def test_form(self):
        with Form(self.env["investment.instrument"]) as form:
            form.name = "Other fund"
            form.type_id = self.type_fund
            self.assertEqual(form.price_base, 1000)
        with Form(self.env["investment.operation"]) as form:
            form.account_id = self.broker_account
            form.instrument_id = self.fund
            form.quantity = 1000
            form.exact_amount = 2500
            self.assertEqual((form.price, form.gross_amount), (2500, 2500))
            form.instrument_id = self.instrument
            self.assertFalse(form.exact_amount)
