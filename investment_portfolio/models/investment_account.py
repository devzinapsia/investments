from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class InvestmentAccount(models.Model):
    """Account of the company at a bank, broker or other institution."""

    _name = "investment.account"
    _description = "Investment account"
    _inherit = ["investment.record.mixin", "mail.thread", "mail.activity.mixin"]
    _order = "name, id"
    _check_company_auto = True

    name = fields.Char(
        required=True, compute="_compute_name", store=True, readonly=False, precompute=True, tracking=True,
    )
    active = fields.Boolean(default=True, tracking=True)
    partner_id = fields.Many2one(
        "res.partner", string="Institution", required=True, index=True, check_company=True,
        ondelete="restrict", tracking=True,
        help="Bank or broker that holds the investments. It is the vendor of the bills.",
    )
    number = fields.Char(string="Account number", copy=False, tracking=True)
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True, tracking=True,
    )
    journal_line_ids = fields.One2many("investment.account.journal", "account_id", string="Journals", copy=True)
    charges_mode = fields.Selection(
        [("per_operation", "With each operation"), ("external", "Billed apart by the institution")],
        string="Charges mode", required=True, default="per_operation", tracking=True,
        help="With each operation, the bill of the charges is created with the purchase or the sale. "
             "Billed apart, it is registered when the institution sends it.",
    )
    charges_journal_id = fields.Many2one(
        "account.journal", string="Charges purchase journal", check_company=True, ondelete="restrict", tracking=True,
        domain="[('type', '=', 'purchase')]",
        help="For what this institution issues: a journal with fiscal documents, or one without them. If empty, the one of "
             "the accounting profile or of the settings.",
    )

    _number_uniq = models.UniqueIndex(
        "(company_id, partner_id, number) WHERE number IS NOT NULL",
        "There is already an account with this number at the institution.",
    )

    @api.constrains("charges_journal_id")
    def _check_charges_journal(self):
        for account in self:
            # sudo: whoever edits the account may not read its journal.
            journal = account.charges_journal_id.sudo()
            if journal and journal.type != "purchase":
                raise ValidationError(_("The journal %(journal)s is not a purchase journal.", journal=journal.display_name))

    @api.depends("partner_id", "number")
    def _compute_name(self):
        for account in self:
            if account.partner_id:
                account.name = " ".join(filter(None, (account.partner_id.name, account.number)))
            else:
                account.name = account.name


class InvestmentAccountJournal(models.Model):
    """Bank journal of an investment account for one currency.

    The journals are created in Accounting; here they are only selected.
    """

    _name = "investment.account.journal"
    _description = "Investment account journal"
    _inherit = ["investment.record.mixin"]
    _fixed_field = "account_id"
    _order = "account_id, id"
    _rec_name = "journal_id"
    _check_company_auto = True

    account_id = fields.Many2one("investment.account", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one(related="account_id.company_id", store=True, index=True, precompute=True)
    currency_id = fields.Many2one("res.currency", required=True, default=lambda self: self.env.company.currency_id)
    journal_id = fields.Many2one(
        "account.journal", string="Bank journal", required=True, check_company=True, ondelete="restrict",
        domain="[('type', '=', 'bank')]",
    )

    _currency_account_uniq = models.Constraint(
        "UNIQUE (account_id, currency_id)",
        "An investment account can have only one journal per currency.",
    )

    @api.constrains("journal_id", "currency_id")
    def _check_journal(self):
        for line in self:
            journal = line.journal_id
            if journal.type != "bank":
                raise ValidationError(_("The journal %(journal)s is not a bank journal.", journal=journal.display_name))
            # A journal without currency works in the one of its company.
            if (journal.currency_id or journal.company_id.currency_id) != line.currency_id:
                raise ValidationError(_(
                    "The journal %(journal)s does not work in %(currency)s.",
                    journal=journal.display_name, currency=line.currency_id.name,
                ))

    def _log_journal_change(self, message):
        for line in self:
            line.account_id._message_log(body=_(
                "%(change)s: %(journal)s (%(currency)s)",
                change=message, journal=line.journal_id.display_name, currency=line.currency_id.name,
            ))

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._log_journal_change(_("Journal added"))
        return lines

    def write(self, vals):
        changed = bool({"journal_id", "currency_id"} & set(vals))
        if changed:
            self._log_journal_change(_("Journal removed"))
        result = super().write(vals)
        if changed:
            self._log_journal_change(_("Journal added"))
        return result

    def unlink(self):
        self._log_journal_change(_("Journal removed"))
        return super().unlink()
