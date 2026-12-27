from odoo import _, api, fields, models
from odoo.exceptions import UserError


class InvestmentOperation(models.Model):
    _inherit = "investment.operation"

    term_deposit_id = fields.Many2one(
        "investment.term.deposit", string="Term deposit", compute="_compute_term_deposit_id")

    @api.depends("instrument_id")
    def _compute_term_deposit_id(self):
        deposits = self.instrument_id._get_term_deposits()
        for operation in self:
            operation.term_deposit_id = deposits.get(operation.instrument_id._origin, False)

    def _get_term_deposit(self):
        self.ensure_one()
        return self.instrument_id._get_term_deposits().get(self.instrument_id, self.env["investment.term.deposit"])

    def _validate_operation(self, profile, is_waiting=False):
        super()._validate_operation(profile, is_waiting)
        if self.instrument_id.type_id.behavior != "deposit":
            return
        deposit = self._get_term_deposit()
        if not deposit:
            raise UserError(_("%(instrument)s has no term deposit.", instrument=self.instrument_id.display_name))
        deposit._check_operation(self)

    def _get_opening_adjustment(self, cost):
        """The interest accrued before is known, so the exchange difference
        can still be told apart."""
        adjustment, adjustment_currency, is_mixed = super()._get_opening_adjustment(cost)
        deposit = self._get_term_deposit()
        if deposit and self.operation_type == "opening":
            return adjustment, deposit.opening_adjustment + deposit.opening_interest, False
        return adjustment, adjustment_currency, is_mixed

    def _cancel(self):
        super()._cancel()
        deposit = self._get_term_deposit()
        if deposit:
            deposit._on_operation_cancelled(self)

    # ------------------------------------------------------------------
    # Documents. Not validated by an accountant yet: the accounts of the
    # interest are only decided here and in the line of the valuation.
    # ------------------------------------------------------------------
    def _get_sale_result_accounts(self, profile):
        if self.instrument_id.type_id.behavior == "deposit":
            return profile.interest_income_account_id, profile.interest_expense_account_id, _("Interest")
        return super()._get_sale_result_accounts(profile)

    def _get_sale_result_parts(self, profile):
        """The adjustment that no valuation has booked, apart from the interest."""
        deposit = self._get_term_deposit()
        if deposit.deposit_type != "uva":
            return super()._get_sale_result_parts(profile)
        adjustment = self.company_currency_id.round(deposit.settled_adjustment - deposit._get_booked_adjustment())
        account = profile.index_adjustment_account_id
        gain, loss, name = self._get_sale_result_accounts(profile)
        if deposit.is_early:
            # What was accrued in excess goes back to the accounts where it was
            # booked: it is not a loss. Not validated by an accountant yet.
            account, loss = account or gain, gain
        return [
            (adjustment, account, account, _("UVA adjustment")),
            (self.company_currency_id.round(self.sale_result - adjustment), gain, loss, name),
        ]

    def _get_asset_line_name(self):
        deposit = self._get_term_deposit()
        if not deposit:
            return super()._get_asset_line_name()
        if self.operation_type == "buy":
            return _("%(instrument)s: capital", instrument=self.instrument_id.display_name)
        if deposit.is_early:
            return _("%(instrument)s: capital and interest, cancelled before the maturity", instrument=self.instrument_id.display_name)
        return _("%(instrument)s: capital and interest", instrument=self.instrument_id.display_name)

    def _prepare_move_vals(self, role, move_type, journal):
        vals = super()._prepare_move_vals(role, move_type, journal)
        deposit = self._get_term_deposit()
        if deposit:
            vals["ref"] = " - ".join(filter(None, (vals["ref"], deposit.certificate or deposit.name)))
        return vals

    def action_open_term_deposit(self):
        self.ensure_one()
        self.check_access("read")
        # The rights on the deposit are checked when its form opens.
        return {
            "type": "ir.actions.act_window", "res_model": "investment.term.deposit", "view_mode": "form",
            "res_id": self._get_term_deposit().id,
        }
