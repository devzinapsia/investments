from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import float_compare, float_round

from ..fields import compare_quantity, round_quantity
from .common import InvestmentCommon


@tagged("post_install", "-at_install")
class TestBigQuantities(InvestmentCommon):
    """The rounding of Odoo adds units to the big numbers with 6 decimals."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_operations()

    def test_round_and_compare(self):
        for value in (3e8, 1e9, 1234567890.123456, 9999999999.0, -1e9):
            self.assertEqual(round_quantity(value, 6), value)
            self.assertEqual(compare_quantity(value, value, 6), 0)
        self.assertEqual(round_quantity(1000000000.1234567, 6), 1000000000.123457)
        self.assertEqual(round_quantity(-300000000.1234565, 6), -300000000.123457)
        self.assertEqual(compare_quantity(1e9, 1000000000.000001, 6), -1)
        self.assertEqual(compare_quantity(1e9 + 1, 1e9, 6), 1)
        self.assertEqual(compare_quantity(1e9, 0, 6), 1)
        # Adding many floats leaves noise, not units.
        self.assertEqual(compare_quantity(sum([900000000.1] * 10), 9000000001.0, 6), 0)
        # The rest are rounded as always.
        for value in (0, 2.6749995, -0.0000005, 1.1 + 2.2, 99999999.1234565):
            self.assertEqual(round_quantity(value, 6), float_round(value, precision_digits=6))
            self.assertEqual(compare_quantity(value, 1, 6), float_compare(value, 1, precision_digits=6))

    def test_stored_value(self):
        operation = self._operation("buy", 1000000000, 1.5)
        self.assertEqual(operation.quantity, 1000000000)
        self.env.flush_all()
        self.env.cr.execute("""
            SELECT operation.quantity::text, ledger.quantity::text, lot.remaining_quantity::text, pool.quantity::text
              FROM investment_operation operation
              JOIN investment_ledger ledger ON ledger.operation_id = operation.id
              JOIN investment_lot lot ON lot.operation_id = operation.id
              JOIN investment_cost_pool pool ON pool.id = ledger.pool_id
             WHERE operation.id = %s""", [operation.id])
        self.assertEqual({float(value) for value in self.env.cr.fetchone()}, {1000000000.0})

    def test_operations(self):
        """Buy, move, sell a part and the rest: nothing is left behind."""
        for method in ("average", "fifo"):
            # A float of 9,000 million has steps of 0.0000019: no 6 decimals there.
            for quantity, extra in (
                (300000000, 0.123456), (1000000000, 0.123456), (1234567890.123456, 0.123456), (9000000000, 1),
            ):
                with self.subTest(method=method, quantity=quantity), self.env.cr.savepoint() as savepoint:
                    self.instrument.write({"cost_method": method, "cost_scope": "account"})
                    self._operation("buy", quantity, 1.5)
                    self._operation("buy", extra, 1.5, 1)
                    self._operation("transfer", quantity, days=2, dest_account_id=self.bank_account.id)
                    self.assertEqual(self._pool(self.broker_account).quantity, extra)
                    self.assertEqual(self._pool(self.bank_account).quantity, quantity)
                    with self.assertRaises(UserError), self.env.cr.savepoint():
                        self._operation("sell", quantity + 1, 2, 3, account_id=self.bank_account.id)
                    self._operation("sell", 1000000.5, 2, 3, account_id=self.bank_account.id)
                    left = self._pool(self.bank_account).quantity
                    self.assertAlmostEqual(left, quantity - 1000000.5, 5)
                    self._operation("sell", left, 2, 4, account_id=self.bank_account.id)
                    pool = self._pool(self.bank_account)
                    self.assertRecordValues(pool, [{"quantity": 0, "cost": 0}])
                    self._assert_books()
                    savepoint.rollback()

    def test_position_and_valuation(self):
        self._operation("buy", 1000000000, 1.5)
        self._set_price(2)
        valuation = self.env["investment.valuation"].create({"company_id": self.company_a.id, "date": self.day})
        valuation.action_calculate()
        valuation.action_confirm()
        self.assertEqual(valuation.result, 500000000)
        self.env.flush_all()
        line = self.env["investment.position.report"].with_context(investment_position_date=str(self.day)).search([
            ("company_id", "=", self.company_a.id)])
        self.assertEqual((line.quantity, line.market_value), (1000000000, 2000000000))
        self._assert_books()
