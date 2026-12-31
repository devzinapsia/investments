from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..fields import Quantity
from .investment_cost_pool import AMOUNT_FIELDS, QUANTITY_PRECISION


class InvestmentLedger(models.Model):
    """Movements of the holdings. Append-only: a cancellation adds the inverse.

    Each one comes from an operation or from a valuation.
    """

    _name = "investment.ledger"
    _description = "Investment ledger"
    _order = "date desc, id desc"

    date = fields.Date(required=True, index=True)
    operation_id = fields.Many2one("investment.operation", index=True, ondelete="restrict")
    valuation_id = fields.Many2one("investment.valuation", index="btree_not_null", ondelete="restrict")
    pool_id = fields.Many2one("investment.cost.pool", required=True, index=True, ondelete="restrict")
    company_id = fields.Many2one("res.company", required=True, index=True, ondelete="restrict")
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    account_id = fields.Many2one(
        "investment.account", index=True, ondelete="restrict",
        help="Empty in the valuation and the accrued interest of a cost unified per company.",
    )
    instrument_id = fields.Many2one("investment.instrument", required=True, index=True, ondelete="restrict")
    quantity = Quantity(digits=QUANTITY_PRECISION)
    cost = fields.Monetary(currency_field="company_currency_id")
    currency_id = fields.Many2one(
        "res.currency", string="Original currency", help="Empty if the cost mixes several currencies.",
    )
    amount_currency = fields.Monetary(string="Cost in original currency")
    adjustment = fields.Monetary(string="Holding adjustment", currency_field="company_currency_id")
    adjustment_currency = fields.Monetary(string="Adjustment in original currency")
    is_adjustment_mixed = fields.Boolean(string="Mixed adjustment")
    index_adjustment = fields.Monetary(
        string="Index adjustment", currency_field="company_currency_id",
        help="Part of the holding adjustment that comes from the index of the instrument.")
    index_value = fields.Float(
        string="Index used", digits=(16, 6), aggregator=None,
        help="The one of its date when it was registered. A later correction of the index does not change it.")
    is_accrual = fields.Boolean(
        string="Accrued interest", help="Interest earned up to the date of the operation, booked before it.")
    reversal_of_id = fields.Many2one("investment.ledger", string="Reversal of", ondelete="restrict")
    reversal_ids = fields.One2many("investment.ledger", "reversal_of_id", string="Reversals")

    _reversal_uniq = models.UniqueIndex(
        "(reversal_of_id) WHERE reversal_of_id IS NOT NULL", "This movement is already reversed.",
    )

    _origin_required = models.Constraint(
        "CHECK ((operation_id IS NULL) != (valuation_id IS NULL) AND "
        "(account_id IS NOT NULL OR valuation_id IS NOT NULL OR is_accrual))",
        "A movement comes from an operation of an account or from a valuation.",
    )

    @api.depends("operation_id", "valuation_id")
    def _compute_display_name(self):
        for line in self:
            line.display_name = (line.operation_id or line.valuation_id).display_name

    def _get_kind(self):
        """See ``investment.cost.pool._get_next_state``."""
        if self.valuation_id or self.operation_id.operation_type == "split" or any(self.mapped("is_accrual")):
            return "adjust"
        quantity = sum(self.mapped("quantity"))
        if self.operation_id.operation_type == "payment" and not quantity:
            return "adjust"
        return "in" if quantity > 0 else "out"

    def _create_reversals(self):
        return self.create([{
            **{name: line[name].id for name in (
                "operation_id", "valuation_id", "pool_id", "company_id", "account_id", "instrument_id", "currency_id")},
            **{name: -line[name] for name in ("quantity", "index_adjustment", *AMOUNT_FIELDS)},
            "date": line.date, "is_adjustment_mixed": line.is_adjustment_mixed, "is_accrual": line.is_accrual,
            "reversal_of_id": line.id,
        } for line in self])

    def write(self, vals):
        raise UserError(_("The movements of the investment ledger cannot be changed."))

    def unlink(self):
        raise UserError(_("The movements of the investment ledger cannot be deleted."))
