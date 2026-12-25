from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

COST_METHODS = [("average", "Weighted average"), ("fifo", "FIFO")]
COST_SCOPES = [("account", "Per account"), ("company", "Unified per company")]


class ResCompany(models.Model):
    _inherit = "res.company"

    # The company chatter keeps who changed each value and when.
    investment_cost_method = fields.Selection(
        COST_METHODS, string="Investment cost method", required=True, default="average", tracking=True,
    )
    investment_cost_scope = fields.Selection(
        COST_SCOPES, string="Investment cost scope", required=True, default="account", tracking=True,
    )
    investment_profile_id = fields.Many2one(
        "investment.accounting.profile", string="Default investment profile", ondelete="restrict", tracking=True,
    )
    investment_posting_mode = fields.Selection(
        [("auto", "Automatic"), ("draft", "Draft")],
        string="Investment operations posting", required=True, default="auto", tracking=True,
    )

    @api.constrains("investment_profile_id")
    def _check_investment_profile_company(self):
        for company in self:
            # sudo: the profile may belong to a company the user cannot read.
            profile = company.investment_profile_id.sudo()
            if profile and profile.company_id != company:
                raise ValidationError(_("The default investment profile belongs to another company."))
