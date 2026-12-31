import re

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .investment_parameter_mixin import PARAMETER_FIELDS
from .res_company import COST_METHODS, COST_SCOPES, DOLLARS

ISIN_RE = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")
PARAMETER_SOURCES = [("instrument", "Instrument"), ("type", "Instrument type"), ("company", "Company settings"),
                     ("operations", "Fixed by the first operation")]


class InvestmentInstrument(models.Model):
    _name = "investment.instrument"
    _description = "Investment instrument"
    _inherit = ["investment.record.mixin", "investment.parameter.mixin", "mail.activity.mixin"]
    _order = "ticker, name, id"
    _rec_names_search = ["name", "ticker", "isin", "listing_ids.code", "fund_manager"]

    name = fields.Char(required=True, tracking=True)
    ticker = fields.Char(copy=False, tracking=True)
    isin = fields.Char(string="ISIN", copy=False, tracking=True)
    fund_manager = fields.Char(
        index=True, tracking=True, help="Company that manages the mutual fund, usually of a bank or broker.")
    fund_depositary = fields.Char(string="Depositary", tracking=True, help="Bank that holds the assets of the mutual fund.")
    cafci_code = fields.Char(string="CAFCI code", copy=False, tracking=True, help="Code of the class of the mutual fund.")
    type_behavior = fields.Selection(related="type_id.behavior", string="Type behavior")
    active = fields.Boolean(default=True, tracking=True)
    type_id = fields.Many2one(
        "investment.instrument.type", string="Instrument type", required=True, index=True,
        ondelete="restrict", tracking=True,
    )
    currency_id = fields.Many2one(
        "res.currency", string="Main currency", required=True, tracking=True,
        default=lambda self: self.env.company.currency_id,
    )
    price_base = fields.Float(
        string="Price base", required=True, default=1.0, digits=(16, 6), tracking=True,
        help="Quantity the price refers to: 1 for stocks and CEDEARs, usually 1,000 for mutual funds.",
    )
    company_id = fields.Many2one(
        "res.company", index=True, tracking=True,
        help="Leave it empty to share the instrument between companies. Once created, it can only be cleared.",
    )
    listing_ids = fields.One2many("investment.instrument.listing", "instrument_id", string="Listings")

    effective_cost_method = fields.Selection(
        COST_METHODS, string="Effective cost method", compute="_compute_effective_parameters",
    )
    cost_method_source = fields.Selection(
        PARAMETER_SOURCES, string="Cost method source", compute="_compute_effective_parameters",
    )
    effective_cost_scope = fields.Selection(
        COST_SCOPES, string="Effective cost scope", compute="_compute_effective_parameters",
    )
    cost_scope_source = fields.Selection(
        PARAMETER_SOURCES, string="Cost scope source", compute="_compute_effective_parameters",
    )
    effective_profile_id = fields.Many2one(
        "investment.accounting.profile", string="Effective accounting profile",
        compute="_compute_effective_parameters",
    )
    profile_source = fields.Selection(
        PARAMETER_SOURCES, string="Accounting profile source", compute="_compute_effective_parameters",
    )
    effective_product_id = fields.Many2one(
        "product.product", string="Effective asset product", compute="_compute_effective_parameters",
    )
    product_source = fields.Selection(
        PARAMETER_SOURCES, string="Asset product source", compute="_compute_effective_parameters",
    )
    effective_price_max_age = fields.Integer(
        string="Effective maximum age of the prices", compute="_compute_effective_parameters",
    )
    price_max_age_source = fields.Selection(
        PARAMETER_SOURCES, string="Maximum age source", compute="_compute_effective_parameters",
    )
    allows_dollar = fields.Boolean(related="type_id.allows_dollar", string="Type allows MEP and CCL")
    effective_dollar = fields.Selection(
        DOLLARS, string="Effective dollar", compute="_compute_effective_parameters",
    )
    dollar_source = fields.Selection(
        PARAMETER_SOURCES, string="Dollar source", compute="_compute_effective_parameters",
    )
    valuation_listing_id = fields.Many2one(
        "investment.instrument.listing", string="Valuation listing", ondelete="restrict", copy=False, tracking=True,
        domain="[('instrument_id', '=', id)]",
        help="Listing whose price values the holdings. If empty: the one in the currency of the company or, without "
             "it, the one in the main currency.",
    )
    is_managed = fields.Boolean(
        string="Managed by other record", readonly=True, copy=False,
        help="Created by another module for its own records, e.g. one for each term deposit. It is not used directly.",
    )
    current_price_id = fields.Many2one("investment.price", string="Current price", compute="_compute_current_price")

    _ticker_uniq = models.UniqueIndex(
        "(type_id, ticker, COALESCE(company_id, 0)) WHERE ticker IS NOT NULL",
        "There is already an instrument of this type with the same ticker.",
    )
    _cafci_code_uniq = models.UniqueIndex(
        "(cafci_code, COALESCE(company_id, 0)) WHERE cafci_code IS NOT NULL",
        "There is already an instrument with the same CAFCI code.",
    )
    _price_base_positive = models.Constraint("CHECK (price_base > 0)", "The price base must be greater than zero.")

    @api.constrains("isin")
    def _check_isin(self):
        for instrument in self:
            if instrument.isin and not ISIN_RE.fullmatch(instrument.isin):
                raise ValidationError(_(
                    "%(isin)s is not a valid ISIN: two letters, nine letters or digits, and a final digit.",
                    isin=instrument.isin,
                ))

    @api.constrains("ticker", "type_id", "company_id")
    def _check_ticker_shared(self):
        """The index covers each company and the shared ones apart; a company
        instrument and a shared one cannot repeat the ticker either."""
        # sudo: a shared instrument is compared with the ones of every company.
        # Only a count is used, and the message does not say which company.
        instruments = self.sudo().with_context(active_test=False)
        for instrument in self.filtered("ticker"):
            if instruments.search_count([
                ("ticker", "=", instrument.ticker), ("type_id", "=", instrument.type_id.id),
                ("company_id", "!=" if not instrument.company_id else "=", False),
            ], limit=1):
                raise ValidationError(_(
                    "The ticker %(ticker)s is already used by another instrument of this type, "
                    "shared or of one company.",
                    ticker=instrument.ticker,
                ))

    @api.depends("name", "ticker")
    def _compute_display_name(self):
        for instrument in self:
            if instrument.ticker and instrument.name:
                instrument.display_name = "[%s] %s" % (instrument.ticker, instrument.name)
            else:
                instrument.display_name = instrument.name or instrument.ticker

    @api.constrains("valuation_listing_id")
    def _check_valuation_listing(self):
        if any(item.valuation_listing_id and item.valuation_listing_id.instrument_id != item for item in self):
            raise ValidationError(_("The valuation listing belongs to another instrument."))

    @api.depends("valuation_listing_id", "listing_ids", "currency_id", "type_id", "price_max_age")
    @api.depends_context("company")
    def _compute_current_price(self):
        for company, instruments in self._origin.grouped(lambda item: item.company_id or self.env.company).items():
            prices = self.env["investment.price"]._get_prices(company, instruments, fields.Date.context_today(self))
            found = {instrument.id: price.id for instrument, price in prices.items()}
            for instrument in self.filtered(lambda item, ids=instruments.ids: item._origin.id in ids):
                instrument.current_price_id = found.get(instrument._origin.id, False)
        self.filtered(lambda item: not item._origin).current_price_id = False

    def _get_valuation_listing(self, company):
        """Listing whose price values the instrument. It never depends on
        which prices are loaded: another one is not used silently."""
        self.ensure_one()
        listings = self.listing_ids.sorted(lambda item: (item.code, item.id))
        return (
            self.valuation_listing_id
            or listings.filtered(lambda item: item.currency_id == company.currency_id)[:1]
            or listings.filtered(lambda item: item.currency_id == self.currency_id)[:1]
        )

    def _get_first_price_date(self, company, day):
        """First date whose prices are valid on ``day``: the ones before a
        split are for the old units."""
        # sudo: called with the holdings already allowed to the user.
        return self.env["investment.operation"].sudo().search([
            ("company_id", "=", company.id), ("instrument_id", "=", self.id), ("operation_type", "=", "split"),
            ("state", "=", "confirmed"), ("trade_date", "<=", day),
        ], order="trade_date desc", limit=1).trade_date

    def _get_waiting_dollar(self, company):
        """An operation that waits for its rate also fixes the dollar: it must
        be confirmed with the one it is waiting for."""
        # sudo: called with the instruments already allowed to the user.
        return self.env["investment.operation"].sudo().search([
            ("company_id", "=", company.id), ("instrument_id", "=", self._origin.id), ("state", "=", "waiting"),
            ("currency_id", "=", self.env["investment.fx.rate"]._get_dollar().id),
        ], limit=1).dollar

    def _get_dollar_type(self, company, day=None):
        """Dollar of the instrument: official, MEP or CCL. Fixed by its first
        operation; ``day`` gives the one it had before a later change."""
        self.ensure_one()
        # sudo: called with the instruments already allowed to the user.
        used = self.env["investment.cost.pool"].sudo()._get_used_pool(company, self._origin)
        if not used:
            waiting = self._get_waiting_dollar(company)
            if waiting:
                return waiting
            return self.type_id.allows_dollar and self._get_effective_parameter("dollar", company)[0] or "official"
        change = day and self.env["investment.operation"].sudo().search([
            ("company_id", "=", company.id), ("instrument_id", "=", self._origin.id), ("state", "=", "confirmed"),
            ("operation_type", "=", "cost_change"), ("trade_date", ">", day), ("old_dollar", "!=", False),
        ], order="trade_date, id", limit=1)
        return change.old_dollar if change else used.dollar

    def _is_fixed_change_allowed(self, new_id):
        # An instrument can be shared later. The opposite would take it away
        # from the other companies.
        return not new_id or super()._is_fixed_change_allowed(new_id)

    def _get_parameter_company(self):
        return self.company_id or self.env.company

    def _get_effective_parameter(self, name, company=None):
        """Resolve a parameter: instrument, instrument type, company settings.

        :param str name: key of ``PARAMETER_FIELDS``
        :param company: company to resolve for, the active one by default. An
            instrument with its own company always uses that one.
        :return: tuple (value, source); the source is False without a value
        """
        self.ensure_one()
        company_field = PARAMETER_FIELDS[name]
        company = self.company_id or company or self.env.company
        instrument = self.with_company(company)
        for value, source in (
            (instrument[name], "instrument"),
            (instrument.type_id[name], "type"),
            (company[company_field] if company_field else False, "company"),
        ):
            if value:
                return value, source
        return self._fields[name].convert_to_record(None, self), False

    @api.depends("company_id", "type_id", "type_id.allows_dollar", *PARAMETER_FIELDS, *("type_id.%s" % name for name in PARAMETER_FIELDS))
    @api.depends_context("company")
    def _compute_effective_parameters(self):
        for instrument in self:
            instrument.effective_cost_method, instrument.cost_method_source = (
                instrument._get_effective_parameter("cost_method"))
            instrument.effective_cost_scope, instrument.cost_scope_source = (
                instrument._get_effective_parameter("cost_scope"))
            instrument.effective_profile_id, instrument.profile_source = (
                instrument._get_effective_parameter("profile_id"))
            instrument.effective_product_id, instrument.product_source = (
                instrument._get_effective_parameter("product_id"))
            instrument.effective_price_max_age, instrument.price_max_age_source = (
                instrument._get_effective_parameter("price_max_age"))
            dollar, source = instrument._get_effective_parameter("dollar")
            is_own = bool(instrument.type_id.allows_dollar and dollar)
            instrument.effective_dollar = dollar if is_own else "official"
            instrument.dollar_source = source if is_own else False
            used = self.env["investment.cost.pool"]._get_used_pool(
                instrument.company_id or self.env.company, instrument._origin)
            waiting = not used and instrument._get_waiting_dollar(instrument.company_id or self.env.company)
            if waiting:
                instrument.effective_dollar, instrument.dollar_source = waiting, "operations"
            if used:
                instrument.effective_cost_method = used.cost_method
                instrument.effective_cost_scope = used.cost_scope
                instrument.effective_dollar = used.dollar
                instrument.cost_method_source = instrument.cost_scope_source = instrument.dollar_source = "operations"

    @api.onchange("type_id")
    def _onchange_type_id(self):
        if self.type_id and not self._origin:
            self.price_base = self.type_id.price_base
            self.currency_id = self.type_id._get_default_currency()

    @api.model
    def _normalize_vals(self, vals):
        for name in ("ticker", "isin"):
            if vals.get(name):
                vals[name] = vals[name].strip().upper() or False

    def _check_managed(self):
        """The instruments of other records are only changed by their flow,
        which works with sudo."""
        if not self.env.su and any(instrument.is_managed for instrument in self):
            raise AccessError(_("This instrument is managed by other record. Change it from there."))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_managed(self):
        self._check_managed()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not self.env.su:
                if vals.get("is_managed"):
                    raise AccessError(_("This instrument is managed by other record. Change it from there."))
                # Explicit, so default_* context keys and user defaults do not reach it.
                vals["is_managed"] = False
            self._normalize_vals(vals)
            if "currency_id" not in vals and vals.get("type_id") and "default_currency_id" not in self.env.context:
                vals["currency_id"] = self.env["investment.instrument.type"].browse(
                    vals["type_id"])._get_default_currency().id
            if "price_base" not in vals and vals.get("type_id"):
                vals["price_base"] = self.env["investment.instrument.type"].browse(vals["type_id"]).price_base
        instruments = super().create(vals_list)
        instruments._create_missing_listings()
        return instruments

    def _create_missing_listings(self):
        """Prices belong to a listing: at least the one of the ticker. Mutual
        funds seldom have one, so their name is used."""
        self.env["investment.instrument.listing"].create([{
            "instrument_id": instrument.id, "code": instrument.ticker or instrument.isin or instrument.name,
            "currency_id": instrument.currency_id.id,
        } for instrument in self if not instrument.listing_ids])

    def write(self, vals):
        if not self.env.su and "is_managed" in vals:
            raise AccessError(_("This instrument is managed by other record. Change it from there."))
        self._check_managed()
        vals = dict(vals)
        self._normalize_vals(vals)
        if "price_base" in vals:
            self.filtered(lambda item: item.price_base != vals["price_base"]).listing_ids._check_no_prices()
        return super().write(vals)
