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

    # Public lists. If empty, nothing is searched.
    investment_index_source = fields.Selection(
        [("bcra", "Central bank")], string="Source of the UVA and CER indexes", default="bcra", tracking=True)
    investment_fund_source = fields.Selection(
        [("cafci", "CAFCI")], string="Source of the mutual funds", default="cafci", tracking=True)
    investment_stock_source = fields.Selection(
        [("byma", "BYMA")], string="Source of the stocks and CEDEARs", tracking=True)

    # Used when the account at the institution and the profile have none.
    investment_charges_journal_id = fields.Many2one(
        "account.journal", string="Investment charges journal", ondelete="restrict", tracking=True,
        domain="[('type', '=', 'purchase')]")
    investment_withholding_journal_id = fields.Many2one(
        "account.journal", string="Investment withholdings journal", ondelete="restrict", tracking=True,
        domain="[('type', '=', 'purchase')]")
    investment_opening_account_id = fields.Many2one(
        "account.account", string="Investment opening balance counterpart", ondelete="restrict", tracking=True)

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
        # sudo: who edits the company may have no access to the instruments.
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

    @api.constrains("investment_charges_journal_id", "investment_withholding_journal_id", "investment_opening_account_id")
    def _check_investment_document_defaults(self):
        # sudo: they may belong to a company the user cannot read.
        for company in self.sudo():
            charges, withholding = company.investment_charges_journal_id, company.investment_withholding_journal_id
            account = company.investment_opening_account_id
            if (any(journal.company_id not in company.parent_ids for journal in charges | withholding)
                    or account and not account.company_ids & company.parent_ids):
                raise ValidationError(_("A journal or an account of the investment settings belongs to another company."))
            for journal in charges | withholding:
                if journal.type != "purchase":
                    raise ValidationError(_("The journal %(journal)s is not a purchase journal.", journal=journal.display_name))
            if self.env["investment.operation"]._uses_fiscal_documents(withholding):
                raise ValidationError(_(
                    "The journal %(journal)s uses fiscal documents. The withholdings need a purchase journal without them.",
                    journal=withholding.display_name))

    def _get_investment_due_dates(self, start, end):
        """What the company has to collect between two dates. Extension point:
        each asset module adds its own, in the language of the environment.

        :return: list of dicts: key (the same in every call), record, date,
            title, lines (texts of the detail) and is_done
        """
        self.ensure_one()
        return []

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
