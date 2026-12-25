from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .res_company import COST_METHODS, COST_SCOPES

# Settings form field -> res.company field. Nothing else can be written.
COMPANY_FIELDS = {
    "cost_method": "investment_cost_method",
    "cost_scope": "investment_cost_scope",
    "profile_id": "investment_profile_id",
    "posting_mode": "investment_posting_mode",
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

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        company = self.env.company
        for name, company_field in COMPANY_FIELDS.items():
            if name in fields_list:
                value = company[company_field]
                values[name] = value.id if isinstance(value, models.BaseModel) else value
        return values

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
        for name, company_field in COMPANY_FIELDS.items():
            if self[name] != company[company_field]:
                value = self[name]
                vals[company_field] = value.id if isinstance(value, models.BaseModel) else value
        if vals:
            # sudo: investment administrators cannot write companies. Limited
            # to the fields above and to the active company, after the checks.
            # The context comes from the browser: it must not switch the audit off.
            company.sudo().with_context(tracking_disable=False, mail_notrack=False).write(vals)
        action = self.env["ir.actions.actions"]._for_xml_id("investment_portfolio.action_investment_settings")
        action["target"] = "main"
        return action
