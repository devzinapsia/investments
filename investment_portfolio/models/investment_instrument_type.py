from odoo import _, api, fields, models

from .res_company import COST_METHODS, COST_SCOPES


class InvestmentInstrumentType(models.Model):
    _name = "investment.instrument.type"
    _description = "Investment instrument type"
    _inherit = ["investment.record.mixin", "investment.parameter.mixin", "mail.activity.mixin"]
    _fixed_field = False  # shared by every company
    _order = "sequence, name, id"

    name = fields.Char(required=True, translate=True, tracking=True)
    code = fields.Char(required=True, tracking=True, help="Stable identifier, used by imports and other modules.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True, tracking=True)
    behavior = fields.Selection(
        [("quantity", "Quantity and price"), ("fund", "Mutual fund")], required=True, default="quantity", tracking=True,
        help="Logic that applies to the instruments of this type. Other modules add their own.",
    )
    price_base = fields.Float(
        string="Default price base", required=True, default=1.0, digits=(16, 6), tracking=True,
        help="Quantity the price refers to, proposed for the new instruments: usually 1,000 for mutual funds.",
    )

    currency_id = fields.Many2one(
        "res.currency", string="Default currency", ondelete="restrict", tracking=True,
        help="Proposed for the new instruments, e.g. dollars for foreign stocks. If empty, the one of the company.",
    )
    effective_cost_method = fields.Selection(
        COST_METHODS, string="Effective cost method", compute="_compute_effective_defaults")
    effective_cost_scope = fields.Selection(
        COST_SCOPES, string="Effective cost scope", compute="_compute_effective_defaults")
    effective_profile_id = fields.Many2one(
        "investment.accounting.profile", string="Effective accounting profile", compute="_compute_effective_defaults")

    _price_base_positive = models.Constraint("CHECK (price_base > 0)", "The price base must be greater than zero.")

    allows_dollar = fields.Boolean(
        string="Allows MEP and CCL", tracking=True,
        help="Its instruments can use the MEP or the CCL dollar, as CEDEARs do. The others always use the official one.",
    )

    _code_uniq = models.Constraint("UNIQUE (code)", "The code of the instrument type must be unique.")

    @api.depends("cost_method", "cost_scope", "profile_id")
    @api.depends_context("company")
    def _compute_effective_defaults(self):
        """What the type gives to its instruments, inherited or not."""
        company = self.env.company
        for item in self:
            item.effective_cost_method = item.cost_method or company.investment_cost_method
            item.effective_cost_scope = item.cost_scope or company.investment_cost_scope
            item.effective_profile_id = item.profile_id or company.investment_profile_id

    def _get_default_currency(self):
        self.ensure_one()
        return self.currency_id if self.currency_id.active else self.env.company.currency_id

    @api.model
    def _set_foreign_stock_dollar(self, companies=None):
        """Foreign stocks use the CCL dollar, unless the company chooses other.
        It is a parameter of each company, so the data file cannot set it."""
        # sudo: whoever creates a company may have no access to the investments.
        instrument_type = self.sudo().env.ref(
            "investment_portfolio.instrument_type_stock_foreign", raise_if_not_found=False)
        if not instrument_type or not instrument_type.allows_dollar:
            return
        for company in companies or instrument_type.env["res.company"].search([]):
            item = instrument_type.with_company(company)
            if not item.dollar:
                item.dollar = "ccl"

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

    def copy_data(self, default=None):
        default = dict(default or {})
        vals_list = super().copy_data(default=default)
        for record, vals in zip(self, vals_list):
            if "code" not in default:
                code = "%s_COPY" % record.code
                while self.with_context(active_test=False).search_count([("code", "=", code)], limit=1):
                    code += "_COPY"
                vals["code"] = code
            if "name" not in default:
                vals["name"] = _("%s (copy)", record.name)
        return vals_list
