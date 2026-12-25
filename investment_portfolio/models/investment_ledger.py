from odoo import _, fields, models
from odoo.exceptions import UserError

from .investment_cost_pool import QUANTITY_PRECISION


class InvestmentLedger(models.Model):
    """Movements of the holdings. Append-only: a cancellation adds the inverse."""

    _name = "investment.ledger"
    _description = "Investment ledger"
    _order = "date desc, id desc"
    _rec_name = "operation_id"

    date = fields.Date(required=True, index=True)
    operation_id = fields.Many2one("investment.operation", required=True, index=True, ondelete="restrict")
    pool_id = fields.Many2one("investment.cost.pool", required=True, index=True, ondelete="restrict")
    company_id = fields.Many2one("res.company", required=True, index=True, ondelete="restrict")
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    account_id = fields.Many2one("investment.account", required=True, index=True, ondelete="restrict")
    instrument_id = fields.Many2one("investment.instrument", required=True, index=True, ondelete="restrict")
    quantity = fields.Float(digits=QUANTITY_PRECISION)
    cost = fields.Monetary(currency_field="company_currency_id")
    currency_id = fields.Many2one(
        "res.currency", string="Original currency", help="Empty if the cost mixes several currencies.",
    )
    amount_currency = fields.Monetary(string="Cost in original currency")
    reversal_of_id = fields.Many2one("investment.ledger", string="Reversal of", ondelete="restrict")
    reversal_ids = fields.One2many("investment.ledger", "reversal_of_id", string="Reversals")

    _reversal_uniq = models.UniqueIndex(
        "(reversal_of_id) WHERE reversal_of_id IS NOT NULL", "This movement is already reversed.",
    )

    def write(self, vals):
        raise UserError(_("The movements of the investment ledger cannot be changed."))

    def unlink(self):
        raise UserError(_("The movements of the investment ledger cannot be deleted."))
