from odoo import fields, models

from ..fields import Quantity
from .investment_cost_pool import QUANTITY_PRECISION


class InvestmentLot(models.Model):
    """Units acquired together. Written only by the operation flow.

    With weighted average the cost of a lot is the original one, kept to trace
    it: the book cost is the average of the pool.
    """

    _name = "investment.lot"
    _description = "Investment lot"
    _order = "date, id"

    pool_id = fields.Many2one("investment.cost.pool", required=True, index=True, ondelete="restrict")
    company_id = fields.Many2one(related="pool_id.company_id", store=True, index=True, precompute=True)
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    instrument_id = fields.Many2one(related="pool_id.instrument_id", store=True, index=True, precompute=True)
    account_id = fields.Many2one("investment.account", required=True, index=True, ondelete="restrict")
    operation_id = fields.Many2one("investment.operation", required=True, index=True, ondelete="restrict")
    origin_lot_id = fields.Many2one(
        "investment.lot", string="Origin lot", index="btree_not_null", ondelete="restrict", help="Lot it was transferred from.",
    )
    date = fields.Date(required=True, string="Acquisition date")
    initial_quantity = Quantity(string="Initial quantity", digits=QUANTITY_PRECISION)
    remaining_quantity = Quantity(string="Remaining quantity", digits=QUANTITY_PRECISION)
    cost = fields.Monetary(string="Initial cost", currency_field="company_currency_id")
    remaining_cost = fields.Monetary(string="Remaining cost", currency_field="company_currency_id")
    currency_id = fields.Many2one("res.currency", string="Original currency", required=True)
    amount_currency = fields.Monetary(string="Initial cost in original currency")
    remaining_amount_currency = fields.Monetary(string="Remaining cost in original currency")
    remaining_adjustment = fields.Monetary(
        string="Remaining adjustment", currency_field="company_currency_id",
        help="Holding results booked by the valuations. Only with FIFO: with weighted average they are in the pool.",
    )
    remaining_adjustment_currency = fields.Monetary(string="Remaining adjustment in original currency")
    rate = fields.Float(digits=(16, 6), string="Exchange rate")
    dollar_gap = fields.Float(
        string="Gap with its dollar", digits=(16, 6),
        help="Dollar of the instrument minus the exchange rate of the purchase. It is booked apart from the price and the "
             "exchange results, by the first valuation or by the sale.",
    )
    adjustment_ids = fields.One2many("investment.lot.adjustment", "lot_id", string="Valuations")
    consumption_ids = fields.One2many("investment.lot.consumption", "lot_id", string="Consumptions")

    _remaining_not_negative = models.Constraint(
        "CHECK (remaining_quantity >= 0)", "The remaining quantity of a lot cannot be negative.",
    )

    def _round_amount(self, name, amount):
        """:param name: one of the AMOUNT_FIELDS"""
        currency = self.currency_id if name.endswith("_currency") else self.company_currency_id
        return currency.round(amount)

    def _add_remaining(self, amounts, sign=1):
        """Add to what is left of the lot, or take from it.

        :param amounts: dict with the quantity or any of the AMOUNT_FIELDS
        """
        self.ensure_one()
        vals = {}
        for name, amount in amounts.items():
            total = self["remaining_%s" % name] + sign * amount
            vals["remaining_%s" % name] = (
                self.pool_id._round_quantity(total) if name == "quantity" else self._round_amount(name, total))
        self.write(vals)

    def _get_pending_gap(self):
        """Gap per unit of currency that no valuation has booked yet."""
        self.ensure_one()
        valuation = self.pool_id.last_valuation_id
        # Operations are never confirmed before the last valuation.
        return 0.0 if valuation and valuation.date >= self.operation_id.trade_date else self.dollar_gap

    def _compute_display_name(self):
        for lot in self:
            lot.display_name = "%s #%s" % (lot.instrument_id.display_name, lot.id)


class InvestmentLotConsumption(models.Model):
    """Which operation consumed which lot. Written only by the operation flow."""

    _name = "investment.lot.consumption"
    _description = "Investment lot consumption"
    _order = "id"
    _rec_name = "lot_id"

    lot_id = fields.Many2one("investment.lot", required=True, index=True, ondelete="restrict")
    operation_id = fields.Many2one("investment.operation", required=True, index=True, ondelete="restrict")
    company_id = fields.Many2one(related="lot_id.company_id", store=True, index=True, precompute=True)
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    currency_id = fields.Many2one(related="lot_id.currency_id", string="Original currency")
    date = fields.Date(related="lot_id.date", string="Acquisition date")
    quantity = Quantity(digits=QUANTITY_PRECISION)
    cost = fields.Monetary(string="Original cost", currency_field="company_currency_id")
    amount_currency = fields.Monetary(string="Cost in original currency")
    adjustment = fields.Monetary(string="Holding adjustment", currency_field="company_currency_id")
    adjustment_currency = fields.Monetary(string="Adjustment in original currency")
    reversed = fields.Boolean(help="The operation was cancelled and the lot got the quantity back.")


class InvestmentLotAdjustment(models.Model):
    """What a valuation, or the interest booked before an operation, added to
    each lot with FIFO. Written only by their flows."""

    _name = "investment.lot.adjustment"
    _description = "Investment lot adjustment"
    _order = "id"
    _rec_name = "lot_id"

    line_id = fields.Many2one("investment.valuation.line", index=True, ondelete="cascade")
    operation_id = fields.Many2one("investment.operation", index="btree_not_null", ondelete="restrict")
    lot_id = fields.Many2one("investment.lot", required=True, index=True, ondelete="restrict")
    company_id = fields.Many2one(related="lot_id.company_id", store=True, index=True, precompute=True)
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    currency_id = fields.Many2one(related="lot_id.currency_id", string="Original currency")
    adjustment = fields.Monetary(string="Holding adjustment", currency_field="company_currency_id")
    adjustment_currency = fields.Monetary(string="Adjustment in original currency")

    _origin_required = models.Constraint(
        "CHECK ((line_id IS NULL) != (operation_id IS NULL))", "An adjustment comes from a valuation or from an operation.")

    def _undo(self):
        for item in self:
            item.lot_id._add_remaining(
                {"adjustment": item.adjustment, "adjustment_currency": item.adjustment_currency}, sign=-1)
