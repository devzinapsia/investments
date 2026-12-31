from odoo import _, models
from odoo.exceptions import UserError


class InvestmentOperation(models.Model):
    _inherit = "investment.operation"

    def _validate_operation(self, profile, is_waiting=False):
        super()._validate_operation(profile, is_waiting)
        if self.behavior != "bond":
            return
        if self.operation_type in ("split", "dividend"):
            raise UserError(_("Bonds have no splits nor dividends."))
        # sudo: as the rest of the confirmation. Only the method of the holding is read.
        method = self.env["investment.cost.pool"].sudo()._get_measurement(self.company_id, self.instrument_id, profile)
        if method == "cost":
            raise UserError(_("Bonds are not measured at cost. Use an accounting profile at fair value."))
        if method != "fair_value":
            # TODO: step 4 of docs/etapa-3-bonos-diseno.md.
            raise UserError(_("Bonds at amortized cost are not available yet. Use an accounting profile at fair value."))
