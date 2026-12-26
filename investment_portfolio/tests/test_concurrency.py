from psycopg2.errors import SerializationFailure

from odoo import api
from odoo.exceptions import UserError
from odoo.sql_db import db_connect
from odoo.tests import BaseCase, get_db_name, tagged
from odoo.tools import mute_logger


# Two real connections need committed data, and the ledger cannot be deleted.
# Run it on purpose, in a scratch database with a default accounting profile:
#   --test-tags investment_concurrency
@tagged("-standard", "-at_install", "post_install", "investment_concurrency")
class TestConcurrency(BaseCase):

    def _open(self):
        cr = db_connect(get_db_name()).cursor()
        self.addCleanup(cr.close)
        return api.Environment(cr, api.SUPERUSER_ID, {"lang": "en_US"})

    def test_two_sales_for_the_same_holding(self):
        env = self._open()
        self.assertTrue(env.company.investment_profile_id, "the scratch database needs a default profile")
        account = env["investment.account"].search([("company_id", "=", env.company.id)], limit=1)
        asset_account = env["account.account"].create({
            "name": "Concurrency", "code": "TCON%s" % (env["account.account"].search_count([]) + 1),
            "account_type": "asset_current",
        })
        product = env["product.product"].create({
            "name": "Concurrency", "type": "service", "property_account_expense_id": asset_account.id,
        })
        instrument = env["investment.instrument"].create({
            "product_id": product.id,
            "name": "Concurrency", "type_id": env.ref("investment_portfolio.instrument_type_stock").id,
        })
        vals = {
            "account_id": account.id, "instrument_id": instrument.id, "trade_date": "2024-03-01", "price": 10,
            "currency_id": env.company.currency_id.id,
        }
        Operation = env["investment.operation"]
        Operation.create({**vals, "operation_type": "buy", "quantity": 100}).action_confirm()
        sales = Operation.create([{**vals, "operation_type": "sell", "quantity": 60}] * 3)
        env.cr.commit()

        first, second, third = (self._open() for _index in range(3))
        # The third one starts, and takes its snapshot, before the first ends.
        third["investment.operation"].browse(sales[2].id).mapped("state")
        first["investment.operation"].browse(sales[0].id).action_confirm()
        first.flush_all()
        with self.assertRaisesRegex(UserError, "Another operation is using"):
            second["investment.operation"].browse(sales[1].id).action_confirm()
        second.cr.rollback()
        first.cr.commit()
        # Odoo runs again the requests that end like this.
        with self.assertRaises(SerializationFailure), mute_logger("odoo.sql_db"):
            third["investment.operation"].browse(sales[2].id).action_confirm()
        third.cr.rollback()
        with self.assertRaisesRegex(UserError, "cannot be taken"):
            third["investment.operation"].browse(sales[2].id).action_confirm()
        third.cr.rollback()

        # A sale that waits only reserves: another one with an old snapshot
        # must still notice it.
        waiting = Operation.create({**vals, "operation_type": "sell", "quantity": 30, "price": 0})
        late = Operation.create({**vals, "operation_type": "sell", "quantity": 20})
        env.cr.commit()
        third["investment.operation"].browse(late.id).mapped("state")
        first["investment.operation"].browse(waiting.id).action_wait()
        first.cr.commit()
        with self.assertRaises(SerializationFailure), mute_logger("odoo.sql_db"):
            third["investment.operation"].browse(late.id).action_confirm()
        third.cr.rollback()
        with self.assertRaisesRegex(UserError, "reserved by sales"):
            third["investment.operation"].browse(late.id).action_confirm()
        third.cr.rollback()

        env.cr.rollback()
        env.invalidate_all()
        self.assertEqual(sales.mapped("state"), ["confirmed", "draft", "draft"])
        pool = env["investment.cost.pool"].search([("instrument_id", "=", instrument.id)])
        self.assertEqual((pool.quantity, pool.cost), (40, 400))
