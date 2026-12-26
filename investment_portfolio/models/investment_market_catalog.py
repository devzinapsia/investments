from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.fields import Domain

INSTRUMENT_TYPES = {
    "stock": "investment_portfolio.instrument_type_stock",
    "cedear": "investment_portfolio.instrument_type_cedear",
    "fund": "investment_portfolio.instrument_type_fund",
}


class InvestmentMarketCatalog(models.Model):
    """Instruments of the market, shipped with the module.

    It is only a list to choose from: nobody can change it, and it does not
    create any instrument until a user loads the chosen ones.
    """

    _name = "investment.market.catalog"
    _description = "Investment market catalog"
    _order = "kind, fund_manager, name, id"
    _rec_names_search = ["name", "code", "fund_manager"]

    kind = fields.Selection(
        [("stock", "Argentine stock"), ("cedear", "CEDEAR"), ("fund", "Mutual fund")], required=True, readonly=True)
    code = fields.Char(required=True, readonly=True, help="Ticker, or CAFCI code of the mutual funds.")
    name = fields.Char(required=True, readonly=True)
    currency_id = fields.Many2one("res.currency", required=True, readonly=True)
    fund_manager = fields.Char(readonly=True, index=True)
    fund_depositary = fields.Char(string="Depositary", readonly=True)
    is_loaded = fields.Boolean(
        string="Loaded", compute="_compute_is_loaded", search="_search_is_loaded",
        help="There is already an instrument for it, active or archived.",
    )

    _code_uniq = models.Constraint("UNIQUE (kind, code)", "The code must be unique in the catalog.")

    @api.depends_context("company")
    def _compute_is_loaded(self):
        loaded = self._filter_loaded()
        for item in self:
            item.is_loaded = item in loaded

    def _search_is_loaded(self, operator, value):
        if operator != "in":
            return NotImplemented
        loaded = Domain("id", "in", self.search([])._filter_loaded().ids)
        return loaded if True in value else ~loaded

    @api.model
    def _get_instrument_types(self):
        return {kind: self.env.ref(xmlid, raise_if_not_found=False) for kind, xmlid in INSTRUMENT_TYPES.items()}

    @api.model
    def _get_text_key(self, text):
        return " ".join((text or "").split()).lower()

    def _filter_loaded(self):
        """The ones that already are instruments of the company, or shared.
        The funds loaded by hand have no CAFCI code: their name is compared."""
        kinds = {instrument_type.id: kind for kind, instrument_type in self._get_instrument_types().items()
                 if instrument_type}
        codes, names = set(), set()
        for instrument in self.env["investment.instrument"].with_context(active_test=False).search_fetch([
            ("type_id", "in", list(kinds)), ("company_id", "in", (False, self.env.company.id)),
        ], ["type_id", "ticker", "name", "cafci_code"]):
            kind = kinds[instrument.type_id.id]
            if kind == "fund":
                codes.add((kind, instrument.cafci_code))
                names.add(self._get_text_key(instrument.name))
            else:
                codes.add((kind, instrument.ticker))
        return self.filtered(
            lambda item: (item.kind, item.code) in codes
            or item.kind == "fund" and self._get_text_key(item.name) in names)

    def action_load(self):
        """Create the instruments of the chosen rows. The ones that already
        exist are skipped and never changed."""
        if not self.env.user.has_group("investment_portfolio.group_investment_accountant"):
            raise AccessError(_("Only accountants can load instruments."))
        self.check_access("read")
        pending = self - self._filter_loaded()
        if not pending:
            raise UserError(_("The chosen instruments are already loaded."))
        inactive = pending.currency_id.filtered(lambda currency: not currency.active)
        if inactive:
            raise UserError(_(
                "Activate first in Accounting the currencies of the chosen instruments: %(currencies)s.",
                currencies=", ".join(inactive.mapped("name")),
            ))
        types = pending._get_instrument_types()
        missing = {item.kind for item in pending if not types[item.kind]}
        if missing:
            raise UserError(_("The instrument type of the chosen instruments does not exist. Update the module."))
        own = pending._get_company_only_codes(types)
        instruments = self.env["investment.instrument"].create([{
            "name": item.name,
            "type_id": types[item.kind].id,
            "currency_id": item.currency_id.id,
            "company_id": self.env.company.id if (types[item.kind].id, item.code) in own else False,
            **({"cafci_code": item.code, "fund_manager": item.fund_manager, "fund_depositary": item.fund_depositary}
               if item.kind == "fund" else {"ticker": item.code}),
        } for item in pending])
        return {
            "type": "ir.actions.act_window", "name": _("Loaded instruments"), "res_model": "investment.instrument",
            "view_mode": "list,form", "domain": [("id", "in", instruments.ids)],
        }

    def _get_company_only_codes(self, types):
        """Tickers another company has for itself: they cannot be shared, so
        the new instrument is only of the active company."""
        # sudo: to know if the ticker is free. Nothing of the other company is shown.
        others = self.env["investment.instrument"].sudo().with_context(active_test=False).search_fetch([
            ("type_id", "in", [item.id for item in types.values() if item]),
            ("ticker", "in", self.filtered(lambda item: item.kind != "fund").mapped("code")),
            ("company_id", "not in", (False, self.env.company.id)),
        ], ["type_id", "ticker"])
        return {(instrument.type_id.id, instrument.ticker) for instrument in others}
