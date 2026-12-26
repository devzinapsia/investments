from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_date

COST_METHODS = [("average", "Weighted average"), ("fifo", "FIFO")]
COST_SCOPES = [("account", "Per account"), ("company", "Unified per company")]
DOLLARS = [("official", "Official dollar"), ("mep", "MEP dollar"), ("ccl", "CCL dollar")]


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
    investment_valuation_mode = fields.Selection(
        [("manual", "Manual"), ("auto", "Automatic")],
        string="Investment valuations confirmation", required=True, default="manual", tracking=True,
    )
    investment_price_max_age = fields.Integer(
        string="Investment price maximum age", required=True, default=5, tracking=True)
    # Listings of one bond: the MEP and CCL dollars are the price in company
    # currency over the price in dollars.
    investment_local_listing_id = fields.Many2one(
        "investment.instrument.listing", string="Reference listing in company currency", ondelete="restrict", tracking=True)
    investment_mep_listing_id = fields.Many2one(
        "investment.instrument.listing", string="Reference MEP listing", ondelete="restrict", tracking=True)
    investment_ccl_listing_id = fields.Many2one(
        "investment.instrument.listing", string="Reference CCL listing", ondelete="restrict", tracking=True)

    _investment_price_max_age_positive = models.Constraint(
        "CHECK (investment_price_max_age > 0)", "The maximum age of the prices must be at least one day.")

    @api.model_create_multi
    def create(self, vals_list):
        companies = super().create(vals_list)
        self.env["investment.instrument.type"]._set_foreign_stock_dollar(companies)
        return companies

    @api.constrains(
        "currency_id", "investment_local_listing_id", "investment_mep_listing_id", "investment_ccl_listing_id")
    def _check_investment_reference_listings(self):
        dollar = self.env["investment.fx.rate"]._get_dollar()
        for company in self.sudo():
            local = company.investment_local_listing_id
            others = company.investment_mep_listing_id | company.investment_ccl_listing_id
            if (local | others).company_id - company:
                raise ValidationError(_("A reference listing belongs to another company."))
            if local and local.currency_id != company.currency_id or others.currency_id - dollar:
                raise ValidationError(_(
                    "The reference listings must be one in the currency of the company and the others in dollars."))
            if len((local | others).instrument_id) > 1:
                raise ValidationError(_("The reference listings must be of the same instrument."))

    @api.constrains("investment_profile_id")
    def _check_investment_profile_company(self):
        for company in self:
            # sudo: the profile may belong to a company the user cannot read.
            profile = company.investment_profile_id.sudo()
            if profile and profile.company_id != company:
                raise ValidationError(_("The default investment profile belongs to another company."))

    def _check_investment_lock_dates(self, date, journals):
        self.ensure_one()
        # sudo: operators cannot read every setting of the company. The
        # exceptions to the lock dates are still the ones of the user.
        company = self.sudo()
        for journal in journals:
            violated = company._get_violated_lock_dates(date, False, journal)
            if violated:
                raise UserError(_(
                    "The date %(date)s is in a locked period: %(locks)s.",
                    date=format_date(self.env, date), locks=company._format_lock_dates(violated),
                ))
