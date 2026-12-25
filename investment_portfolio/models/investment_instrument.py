import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .investment_parameter_mixin import PARAMETER_FIELDS
from .res_company import COST_METHODS, COST_SCOPES

ISIN_RE = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")
PARAMETER_SOURCES = [("instrument", "Instrument"), ("type", "Instrument type"), ("company", "Company settings"),
                     ("operations", "Fixed by the first operation")]


class InvestmentInstrument(models.Model):
    _name = "investment.instrument"
    _description = "Investment instrument"
    _inherit = ["investment.record.mixin", "investment.parameter.mixin", "mail.activity.mixin"]
    _order = "ticker, name, id"
    _rec_names_search = ["name", "ticker", "isin", "listing_ids.code"]

    name = fields.Char(required=True, tracking=True)
    ticker = fields.Char(copy=False, tracking=True)
    isin = fields.Char(string="ISIN", copy=False, tracking=True)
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
        help="Quantity the price refers to: 1 for stocks and CEDEARs.",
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

    _ticker_uniq = models.UniqueIndex(
        "(type_id, ticker, COALESCE(company_id, 0)) WHERE ticker IS NOT NULL",
        "There is already an instrument of this type with the same ticker.",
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

    @api.depends("company_id", "type_id", *PARAMETER_FIELDS, *("type_id.%s" % name for name in PARAMETER_FIELDS))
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
            used = self.env["investment.cost.pool"]._get_used_pool(
                instrument.company_id or self.env.company, instrument._origin)
            if used:
                instrument.effective_cost_method = used.cost_method
                instrument.effective_cost_scope = used.cost_scope
                instrument.cost_method_source = instrument.cost_scope_source = "operations"

    @api.model
    def _normalize_vals(self, vals):
        for name in ("ticker", "isin"):
            if vals.get(name):
                vals[name] = vals[name].strip().upper() or False

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._normalize_vals(vals)
        return super().create(vals_list)

    def write(self, vals):
        vals = dict(vals)
        self._normalize_vals(vals)
        return super().write(vals)
