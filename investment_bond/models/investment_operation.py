from odoo import _, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date


class InvestmentOperation(models.Model):
    _inherit = "investment.operation"

    bond_collection_id = fields.Many2one(
        "investment.bond.collection", string="Bond collection", compute="_compute_bond_collection_id")

    def _compute_bond_collection_id(self):
        lines = self.env["investment.bond.collection.line"].search([("operation_id", "in", self._origin.ids)])
        collections = {line.operation_id: line.collection_id for line in lines}
        for operation in self:
            operation.bond_collection_id = collections.get(operation._origin, False)

    def action_open_bond_collection(self):
        self.ensure_one()
        self.check_access("read")
        # The rights on the collection are checked when its form opens.
        return {
            "type": "ir.actions.act_window", "res_model": "investment.bond.collection", "view_mode": "form",
            "views": [(False, "form")], "res_id": self.bond_collection_id.id,
        }

    def _prepare_holding(self, pools):
        """What is bought, sold or moved from the payment date on would take
        part of a value that the payment has already returned."""
        super()._prepare_holding(pools)
        if self.instrument_id.type_id.behavior != "bond" or self.operation_type == "payment":
            return
        pending = self.instrument_id._get_pending_payments(self.company_id, self.trade_date).sorted("payment_date")
        if pending:
            raise UserError(_(
                "%(bond)s has a payment of %(date)s that was not registered. Register its collection before the operations "
                "of that date or later.",
                bond=self.instrument_id.display_name, date=format_date(self.env, pending[0].payment_date)))
        # sudo: only the date and number, of the company of the operation.
        later = self.env["investment.bond.collection"].sudo().search([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id),
            ("state", "=", "confirmed"), ("payment_date", ">", self.trade_date)], order="payment_date", limit=1)
        if later:
            raise UserError(_(
                "%(bond)s already has the collection %(collection)s of %(date)s. Cancel it to register an operation before it.",
                bond=self.instrument_id.display_name, collection=later.display_name,
                date=format_date(self.env, later.payment_date)))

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
