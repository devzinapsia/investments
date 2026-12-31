from odoo import api, fields, models


class InvestmentValuation(models.Model):
    _inherit = "investment.valuation"

    incomplete_bonds = fields.Char(string="Bonds with an incomplete schedule", compute="_compute_incomplete_bonds")

    @api.depends("state", "line_ids.pool_id")
    def _compute_incomplete_bonds(self):
        """Their pending payments cannot be known, so nothing stops them."""
        for valuation in self:
            bonds = valuation.line_ids.pool_id.instrument_id.filtered(
                lambda item: item.type_id.behavior == "bond" and not item.is_schedule_complete)
            valuation.incomplete_bonds = (
                ", ".join(bonds.mapped("display_name")) if valuation.state == "draft" and bonds else False)

    def _get_pending_pools(self, pools):
        pending = pools.instrument_id._get_pending_payments(self.company_id, self.date).instrument_id
        return super()._get_pending_pools(pools) | pools.filtered(lambda pool: pool.instrument_id in pending)
