from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.fields import Command

from .res_company import COST_METHODS, COST_SCOPES

# Settings form field -> res.company field. Nothing else can be written.
COMPANY_FIELDS = {
    "cost_method": "investment_cost_method",
    "cost_scope": "investment_cost_scope",
    "profile_id": "investment_profile_id",
    "posting_mode": "investment_posting_mode",
    "valuation_mode": "investment_valuation_mode",
    "price_max_age": "investment_price_max_age",
    "local_listing_id": "investment_local_listing_id",
    "mep_listing_id": "investment_mep_listing_id",
    "ccl_listing_id": "investment_ccl_listing_id",
    "charges_journal_id": "investment_charges_journal_id",
    "withholding_journal_id": "investment_withholding_journal_id",
    "opening_account_id": "investment_opening_account_id",
    "index_source": "investment_index_source",
    "fund_source": "investment_fund_source",
    "stock_source": "investment_stock_source",
}


class InvestmentSettings(models.TransientModel):
    """Investment settings of the active company.

    Own model instead of res.config.settings, which only system
    administrators can use: here the investment administrators decide.
    """

    _name = "investment.settings"
    _description = "Investment settings"
    _check_company_auto = True

    company_id = fields.Many2one("res.company", required=True, readonly=True, default=lambda self: self.env.company)
    cost_method = fields.Selection(COST_METHODS, string="Cost method", required=True)
    cost_scope = fields.Selection(COST_SCOPES, string="Cost scope", required=True)
    profile_id = fields.Many2one(
        "investment.accounting.profile", string="Default accounting profile", check_company=True,
        ondelete="cascade",
    )
    posting_mode = fields.Selection(
        [("auto", "Automatic"), ("draft", "Draft")], string="Operations posting", required=True,
    )

    valuation_mode = fields.Selection(
        [("manual", "Manual"), ("auto", "Automatic")], string="Valuations confirmation", required=True)
    price_max_age = fields.Integer(string="Maximum age of the prices", required=True)
    local_listing_id = fields.Many2one(
        "investment.instrument.listing", string="Listing in company currency", ondelete="cascade")
    mep_listing_id = fields.Many2one("investment.instrument.listing", string="MEP listing", ondelete="cascade")
    ccl_listing_id = fields.Many2one("investment.instrument.listing", string="CCL listing", ondelete="cascade")

    charges_journal_id = fields.Many2one(
        "account.journal", string="Charges journal", check_company=True, ondelete="cascade",
        domain="[('type', '=', 'purchase')]")
    withholding_journal_id = fields.Many2one(
        "account.journal", string="Withholdings journal", check_company=True, ondelete="cascade",
        domain="[('type', '=', 'purchase')]")
    opening_account_id = fields.Many2one(
        "account.account", string="Opening balance counterpart", check_company=True, ondelete="cascade")

    index_source = fields.Selection([("bcra", "Central bank")], string="Source of the UVA and CER indexes")
    fund_source = fields.Selection([("cafci", "CAFCI")], string="Source of the mutual funds")
    stock_source = fields.Selection([("byma", "BYMA")], string="Source of the stocks and CEDEARs")

    is_transfer_account_missing = fields.Boolean(
        string="Transfer account missing", compute="_compute_transfer_setup")
    is_transfer_model_missing = fields.Boolean(
        string="Transfer model missing", compute="_compute_transfer_setup")

    @api.depends("company_id")
    def _compute_transfer_setup(self):
        """The standard internal transfers need both. They are set up in Accounting."""
        for settings in self:
            account = settings.company_id.transfer_account_id
            settings.is_transfer_account_missing = not account
            settings.is_transfer_model_missing = not account or not self.env["account.reconcile.model"].search_count([
                ("company_id", "=", settings.company_id.id), ("line_ids.account_id", "=", account.id),
            ], limit=1)

    @api.model
    def _get_company_fields(self):
        """Fields of the form and the ones of the company they save. Extension
        point: only what is listed here can be written."""
        return dict(COMPANY_FIELDS)

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        company = self.env.company
        for name, company_field in self._get_company_fields().items():
            if name in fields_list:
                values[name] = self._convert_company_value(name, company[company_field])
        return values

    @api.model
    def _convert_company_value(self, name, value):
        """Value of a field of the form, to write it or to use it as default."""
        if self._fields[name].type == "many2many":
            return [Command.set(value.ids)]
        return value.id if isinstance(value, models.BaseModel) else value

    def execute(self):
        """Save the settings; called by the Settings screen (base_settings)."""
        self.ensure_one()
        if not self.env.user.has_group("investment_portfolio.group_investment_admin"):
            raise AccessError(_("Only investment administrators can change these settings."))
        # The record comes from the browser: only the active company, which
        # Odoo has checked against the companies of the user.
        company = self.env.company
        if self.company_id != company:
            raise UserError(_("The active company has changed. Open the settings again."))
        vals = {}
        for name, company_field in self._get_company_fields().items():
            if self[name] != company[company_field]:
                vals[company_field] = self._convert_company_value(name, self[name])
        if vals:
            # sudo: investment administrators cannot write companies. Limited
            # to the fields above and to the active company, after the checks.
            # The context comes from the browser: it must not switch the audit off.
            company.sudo().with_context(tracking_disable=False, mail_notrack=False).write(vals)
        action = self.env["ir.actions.actions"]._for_xml_id("investment_portfolio.action_investment_settings")
        action["target"] = "main"
        return action
