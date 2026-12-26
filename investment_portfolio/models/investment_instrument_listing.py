from odoo import _, api, fields, models
from odoo.exceptions import UserError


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
        listings = super().create(vals_list)
        listings.instrument_id._check_managed()
        return listings

    @api.ondelete(at_uninstall=False)
    def _unlink_except_managed(self):
        self.instrument_id._check_managed()

    def write(self, vals):
        self.instrument_id._check_managed()
        vals = dict(vals)
        self._normalize_vals(vals)
        if any(listing.currency_id.id != vals.get("currency_id", listing.currency_id.id) for listing in self):
            self._check_no_prices()
        return super().write(vals)

    def _check_no_prices(self):
        """The prices are in the currency of the listing and for the price base
        of the instrument: changing them would rewrite the history."""
        # sudo: the prices may belong to a company the user cannot read.
        price = self.env["investment.price"].sudo().search([("listing_id", "in", self.ids)], limit=1)
        if price:
            raise UserError(_(
                "%(listing)s already has prices: its currency and its price base cannot be changed. "
                "Delete the prices or create another listing.",
                listing=price.listing_id.code,
            ))
