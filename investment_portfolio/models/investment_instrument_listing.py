from odoo import api, fields, models


class InvestmentInstrumentListing(models.Model):
    """One way an instrument is traded, e.g. AL30, AL30D and AL30C."""

    _name = "investment.instrument.listing"
    _description = "Investment instrument listing"
    _inherit = ["investment.record.mixin"]
    _fixed_field = "instrument_id"
    _order = "instrument_id, code, id"
    _rec_name = "code"

    instrument_id = fields.Many2one("investment.instrument", required=True, index=True, ondelete="cascade")
    code = fields.Char(required=True)
    currency_id = fields.Many2one("res.currency", required=True, default=lambda self: self.env.company.currency_id)
    company_id = fields.Many2one(related="instrument_id.company_id", store=True, index=True)

    _code_instrument_uniq = models.Constraint(
        "UNIQUE (instrument_id, code)",
        "The code of the listing must be unique per instrument.",
    )

    @api.model
    def _normalize_vals(self, vals):
        if vals.get("code"):
            vals["code"] = vals["code"].strip().upper()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._normalize_vals(vals)
        return super().create(vals_list)

    def write(self, vals):
        vals = dict(vals)
        self._normalize_vals(vals)
        return super().write(vals)
