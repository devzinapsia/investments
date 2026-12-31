from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date


class InvestmentOperation(models.Model):
    _inherit = "investment.operation"

    bond_collection_id = fields.Many2one(
        "investment.bond.collection", string="Bond collection", compute="_compute_bond_collection_id")

    is_original_cost = fields.Boolean(
        string="It is the original cost",
        help="The exact total cost is what the bond was bought for. The part of the capital paid back since then is taken "
             "from it, with the schedule of the bond. If not set, it is what is left of the cost at the cut-off date.",
    )
    opening_residual_value = fields.Float(
        string="Residual value at the cut-off date", digits=(16, 6), compute="_compute_opening_bond")
    remaining_cost = fields.Monetary(string="Remaining cost", compute="_compute_opening_bond")
    missed_payment_date = fields.Date(
        string="Payment in progress", compute="_compute_opening_bond")

    # ------------------------------------------------------------------
    # Opening balance of a bond that has already paid
    # ------------------------------------------------------------------
    @api.depends("operation_type", "instrument_id", "trade_date", "acquisition_date", "opening_cost", "is_original_cost",
                 "gross_amount", "state")
    def _compute_opening_bond(self):
        for operation in self:
            residual, missed = 0.0, False
            bond, day = operation.instrument_id, operation.trade_date
            if operation.operation_type == "opening" and operation.behavior == "bond" and day:
                payments = bond.payment_ids.filtered("payment_date").sorted("payment_date")
                residual = 100 - sum(payments.filtered(lambda item: item.payment_date <= day).mapped("amortization_amount"))
                if not operation.acquisition_date:
                    # In progress: the cut-off is after its record date.
                    missed = payments.filtered(
                        lambda item: item._get_record_date() < day < item.payment_date)[:1].payment_date
            operation.update({
                "opening_residual_value": residual, "missed_payment_date": missed,
                "remaining_cost": operation._get_fixed_amount()
                if operation.state in (False, "draft") and operation.is_original_cost else operation.gross_amount})

    @api.onchange("operation_type", "instrument_id")
    def _onchange_original_cost(self):
        if self.operation_type != "opening" or self.behavior != "bond":
            self.is_original_cost = False

    @api.onchange("is_original_cost", "acquisition_date", "trade_date")
    def _onchange_remaining_cost(self):
        if self._has_opening_cost():
            self.price = self._get_implied_price()

    @api.depends("is_original_cost", "acquisition_date", "trade_date")
    def _compute_amounts(self):
        return super()._compute_amounts()

    def _get_fixed_amount(self):
        """What the user entered is kept: everything else uses what is left."""
        amount = super()._get_fixed_amount()
        if self.operation_type != "opening" or not self.is_original_cost or not self.acquisition_date or not self.trade_date:
            return amount
        currency = self.currency_id or self.env.company.currency_id
        return currency.round(amount * self.instrument_id._get_remaining_capital(self.acquisition_date, self.trade_date))

    def _validate_opening_bond(self):
        is_opening = self.operation_type == "opening" and self.behavior == "bond"
        if self.is_original_cost and not is_opening:
            raise UserError(_("Only the opening balances of bonds have an original cost."))
        if not is_opening:
            return
        bond = self.instrument_id
        if bond._is_matured(self.trade_date):
            raise UserError(_(
                "%(bond)s matured on %(date)s: there is nothing left to load at the cut-off date.",
                bond=bond.display_name, date=format_date(self.env, bond.maturity_date)))
        if not self.is_original_cost:
            return
        if not self.opening_cost or not self.acquisition_date:
            raise UserError(_("To calculate what is left of the original cost, enter the exact total cost and the original "
                              "purchase date."))
        if not bond.is_schedule_complete:
            raise UserError(_(
                "The schedule of %(bond)s is not complete: what is left of the original cost cannot be calculated. Complete "
                "it, or enter the remaining cost.", bond=bond.display_name))

    def write(self, vals):
        if "is_original_cost" in vals and any(operation.state != "draft" for operation in self):
            raise UserError(_("Only draft operations can be changed. Cancel it and register it again."))
        return super().write(vals)

    # ------------------------------------------------------------------
    # Collections
    # ------------------------------------------------------------------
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
        self._validate_opening_bond()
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
