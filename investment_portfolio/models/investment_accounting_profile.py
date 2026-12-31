from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

RESULT_ACCOUNT_FIELDS = (
    "interest_income_account_id", "interest_expense_account_id",
    "sale_gain_account_id", "sale_loss_account_id",
    "holding_gain_account_id", "holding_loss_account_id",
    "exchange_gain_account_id", "exchange_loss_account_id",
    "dividend_income_account_id", "dollar_gap_account_id", "index_adjustment_account_id",
)
MEASUREMENT_METHODS = [("fair_value", "Fair value"), ("amortized_cost", "Amortized cost"), ("cost", "Cost")]


class InvestmentAccountingProfile(models.Model):
    """How the investments of a company are booked.

    Accounting is set up first: the profile only selects journals and
    accounts that already exist, the module never creates them.
    """

    _name = "investment.accounting.profile"
    _description = "Investment accounting profile"
    _inherit = ["investment.record.mixin", "mail.thread", "mail.activity.mixin"]
    _order = "name, id"
    _check_company_auto = True

    name = fields.Char(required=True, tracking=True)
    active = fields.Boolean(default=True, tracking=True)
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True, tracking=True,
    )
    measurement_method = fields.Selection(
        MEASUREMENT_METHODS,
        string="Measurement method", required=True, default="fair_value", tracking=True,
        help="How the holdings are measured. At fair value the purchase charges are expenses; "
             "with the other methods they are part of the cost. The instruments that already have operations "
             "keep the method of the first one.",
    )
    asset_journal_id = fields.Many2one(
        "account.journal", string="Asset purchase journal", required=True, check_company=True, tracking=True,
        ondelete="restrict", domain="[('type', '=', 'purchase')]",
        help="Purchase journal without fiscal documents, for the bills and credit notes of the assets.",
    )
    charges_journal_id = fields.Many2one(
        "account.journal", string="Charges purchase journal", check_company=True, tracking=True,
        ondelete="restrict", domain="[('type', '=', 'purchase')]",
        help="For the bills of commissions, fees and VAT, with fiscal documents or without them. The one of the account at "
             "the institution goes first. If both are empty, the one of the settings.",
    )
    charge_product_ids = fields.Many2many(
        "product.product", string="Charge products", check_company=True, tracking=True,
        domain="[('type', '=', 'service')]",
        help="Commissions, fees and other charges the operations can use. Each one sets its expense account and VAT.",
    )
    misc_journal_id = fields.Many2one(
        "account.journal", string="Result journal", required=True, check_company=True, tracking=True,
        ondelete="restrict", domain="[('type', '=', 'general')]",
        help="Miscellaneous journal, for the results and the opening balances.",
    )
    payable_account_id = fields.Many2one(
        "account.account", string="Investments payable account", required=True, check_company=True, tracking=True,
        ondelete="restrict", domain="[('account_type', '=', 'liability_payable')]",
        help="Payable account of the investment documents. Use one other than the trade payables.",
    )
    opening_account_id = fields.Many2one(
        "account.account", string="Opening balance counterpart", check_company=True, tracking=True,
        ondelete="restrict",
        help="Counterpart of the opening balance entries of the investments. If empty, the one of the settings.",
    )
    interest_income_account_id = fields.Many2one(
        "account.account", string="Interest income account", required=True, check_company=True, tracking=True,
        ondelete="restrict", domain="[('internal_group', 'in', ('income', 'expense'))]",
        help="Also used for the gains whose own account is empty.",
    )
    interest_expense_account_id = fields.Many2one(
        "account.account", string="Interest expense account", required=True, check_company=True, tracking=True,
        ondelete="restrict", domain="[('internal_group', 'in', ('income', 'expense'))]",
        help="Also used for the losses whose own account is empty.",
    )
    sale_gain_account_id = fields.Many2one(
        "account.account", string="Sale gain account", check_company=True, tracking=True,
        ondelete="restrict", domain="[('internal_group', 'in', ('income', 'expense'))]",
        help="If empty, the interest income account is used.",
    )
    sale_loss_account_id = fields.Many2one(
        "account.account", string="Sale loss account", check_company=True, tracking=True,
        ondelete="restrict", domain="[('internal_group', 'in', ('income', 'expense'))]",
        help="If empty, the interest expense account is used.",
    )
    holding_gain_account_id = fields.Many2one(
        "account.account", string="Holding gain account", check_company=True, tracking=True,
        ondelete="restrict", domain="[('internal_group', 'in', ('income', 'expense'))]",
        help="If empty, the interest income account is used.",
    )
    holding_loss_account_id = fields.Many2one(
        "account.account", string="Holding loss account", check_company=True, tracking=True,
        ondelete="restrict", domain="[('internal_group', 'in', ('income', 'expense'))]",
        help="If empty, the interest expense account is used.",
    )
    exchange_gain_account_id = fields.Many2one(
        "account.account", string="Exchange gain account", check_company=True, tracking=True,
        ondelete="restrict", domain="[('internal_group', 'in', ('income', 'expense'))]",
        help="If empty, the interest income account is used.",
    )
    exchange_loss_account_id = fields.Many2one(
        "account.account", string="Exchange loss account", check_company=True, tracking=True,
        ondelete="restrict", domain="[('internal_group', 'in', ('income', 'expense'))]",
        help="If empty, the interest expense account is used.",
    )

    dollar_gap_account_id = fields.Many2one(
        "account.account", string="Gap between dollars account", check_company=True, tracking=True,
        ondelete="restrict", domain="[('internal_group', 'in', ('income', 'expense'))]",
        help="Difference between the rate of a purchase and the MEP or CCL dollar of its instrument. "
             "If empty, the exchange accounts are used.",
    )
    index_adjustment_account_id = fields.Many2one(
        "account.account", string="Index adjustment account", check_company=True, tracking=True,
        ondelete="restrict", domain="[('internal_group', 'in', ('income', 'expense'))]",
        help="Adjustment of the capital by an index, such as UVA or CER. If empty, the interest accounts are used.",
    )
    dividend_income_account_id = fields.Many2one(
        "account.account", string="Dividend income account", check_company=True, tracking=True,
        ondelete="restrict", domain="[('internal_group', 'in', ('income', 'expense'))]",
        help="If empty, the interest income account is used.",
    )

    _name_company_uniq = models.Constraint(
        "UNIQUE (name, company_id)",
        "The name of the accounting profile must be unique per company.",
    )

    @api.constrains("asset_journal_id", "charges_journal_id", "misc_journal_id")
    def _check_journals(self):
        for profile in self:
            for journal, journal_type in (
                (profile.asset_journal_id, "purchase"),
                (profile.charges_journal_id, "purchase"),
                (profile.misc_journal_id, "general"),
            ):
                if journal and journal.type != journal_type:
                    raise ValidationError(_(
                        "The type of the journal %(journal)s is not the one this profile needs.",
                        journal=journal.display_name,
                    ))
            # The field belongs to l10n_latam_invoice_document, which is not a dependency.
            asset_journal = profile.asset_journal_id
            if "l10n_latam_use_documents" in asset_journal._fields and asset_journal.l10n_latam_use_documents:
                raise ValidationError(_(
                    "The journal %(journal)s uses fiscal documents. The assets need a purchase journal without them.",
                    journal=asset_journal.display_name,
                ))

    @api.constrains("payable_account_id", *RESULT_ACCOUNT_FIELDS)
    def _check_accounts(self):
        for profile in self:
            if profile.payable_account_id.account_type != "liability_payable":
                raise ValidationError(_(
                    "The account %(account)s is not a payable account.",
                    account=profile.payable_account_id.display_name,
                ))
            for field_name in RESULT_ACCOUNT_FIELDS:
                account = profile[field_name]
                if account and account.internal_group not in ("income", "expense"):
                    raise ValidationError(_(
                        "The account %(account)s is not an income or expense account.",
                        account=account.display_name,
                    ))

    def copy_data(self, default=None):
        vals_list = super().copy_data(default=default)
        if "name" not in (default or {}):
            for profile, vals in zip(self, vals_list):
                vals["name"] = _("%s (copy)", profile.name)
        return vals_list
