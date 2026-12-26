from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class InvestmentInstrumentType(models.Model):
    _inherit = "investment.instrument.type"

    behavior = fields.Selection(selection_add=[("deposit", "Term deposit")], ondelete={"deposit": "set default"})

    @api.constrains("behavior", "allows_dollar")
    def _check_deposit_dollar(self):
        if any(item.behavior == "deposit" and item.allows_dollar for item in self):
            raise ValidationError(_("Term deposits always use the official rate: they do not allow MEP nor CCL."))

    def write(self, vals):
        if "behavior" in vals:
            changed = self.filtered(
                lambda item: item.behavior != vals["behavior"] and "deposit" in (item.behavior, vals["behavior"]))
            # sudo: only to know if there are any, in any company.
            if changed and self.env["investment.instrument"].sudo().with_context(active_test=False).search_count(
                    [("type_id", "in", changed.ids)], limit=1):
                raise UserError(_("The behavior of a type with instruments cannot be changed to or from term deposit."))
        return super().write(vals)


class InvestmentInstrument(models.Model):
    _inherit = "investment.instrument"

    @api.constrains("type_id", "is_managed")
    def _check_deposit_type(self):
        if any(item.type_id.behavior == "deposit" and not item.is_managed for item in self):
            raise ValidationError(_("Register the term deposits in Operations > Term deposits: they create their own instrument."))

    def _get_term_deposits(self):
        """:return: dict {instrument: its term deposit}"""
        # sudo: called with the instruments already allowed to the user.
        deposits = self.env["investment.term.deposit"].sudo().search([("instrument_id", "in", self._origin.ids)])
        return {deposit.instrument_id: deposit for deposit in deposits}
