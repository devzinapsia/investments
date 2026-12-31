from odoo import api, fields, models


class InvestmentTermDepositOpening(models.TransientModel):
    """Opening balance of a term deposit that was already in force.

    The deposit comes from the browser: its values are read with the rights of
    the user, so the ones of another company are never shown.
    """

    _name = "investment.term.deposit.opening"
    _description = "Investment term deposit opening balance"

    deposit_id = fields.Many2one("investment.term.deposit", string="Term deposit", required=True, ondelete="cascade")
    company_id = fields.Many2one(related="deposit_id.company_id", related_sudo=False)
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    currency_id = fields.Many2one(related="deposit_id.currency_id", related_sudo=False)
    start_date = fields.Date(related="deposit_id.start_date", related_sudo=False)
    capital = fields.Monetary(related="deposit_id.capital", related_sudo=False)
    date = fields.Date(
        string="Cut-off date", required=True, default=fields.Date.context_today,
        help="Date of the opening balance and of its entry. The results are calculated from this date on.",
    )
    interest = fields.Monetary(
        string="Interest at the cut-off date", compute="_compute_interest", compute_sudo=False, store=True, readonly=False,
        precompute=True, help="Accrued up to the cut-off date. It can be changed to match the accounting.",
    )
    deposit_type = fields.Selection(related="deposit_id.deposit_type", related_sudo=False)
    adjustment = fields.Monetary(
        string="UVA adjustment at the cut-off date", compute="_compute_interest", compute_sudo=False, store=True,
        readonly=False, precompute=True, help="Up to the cut-off date. It can be changed to match the accounting.",
    )
    is_index_missing = fields.Boolean(compute="_compute_is_index_missing", compute_sudo=False)
    is_foreign = fields.Boolean(compute="_compute_is_foreign", compute_sudo=False)
    rate = fields.Float(
        string="Exchange rate", digits=(16, 6), compute="_compute_rate", compute_sudo=False, store=True, readonly=False,
        precompute=True, help="Official one of the cut-off date. It can be changed to match the accounting.",
    )
    book_value = fields.Monetary(
        string="Book value at the cut-off date", currency_field="company_currency_id", compute="_compute_book_value")
    without_entry = fields.Boolean(
        string="Without journal entry",
        help="Use it when the balance is already in the opening entry of the accounting.",
    )

    @api.depends("deposit_id", "date")
    def _compute_interest(self):
        for wizard in self:
            deposit = wizard.deposit_id
            wizard.adjustment, wizard.interest = (
                deposit and wizard.date and deposit._get_amounts(wizard.date) or (0.0, 0.0))

    @api.depends("deposit_id", "date")
    def _compute_is_index_missing(self):
        for wizard in self:
            wizard.is_index_missing = bool(
                wizard.deposit_id and wizard.date) and wizard.deposit_id._get_amounts(wizard.date) is None

    @api.depends("deposit_id")
    def _compute_is_foreign(self):
        for wizard in self:
            wizard.is_foreign = wizard.currency_id != wizard.company_currency_id

    @api.depends("deposit_id", "date")
    def _compute_rate(self):
        for wizard in self:
            wizard.rate = wizard.deposit_id._get_official_rate(wizard.date) if wizard.deposit_id and wizard.date else 0.0

    @api.depends("capital", "adjustment", "interest", "rate")
    def _compute_book_value(self):
        for wizard in self:
            wizard.book_value = wizard.company_currency_id.round(
                (wizard.capital + wizard.adjustment + wizard.interest) * wizard.rate)

    def action_load(self):
        self.ensure_one()
        # The deposit comes from the browser: its rights are checked there.
        with self.deposit_id._log_rejection("opening balance"):
            self.deposit_id._load_opening(self.date, self.interest, self.rate, self.without_entry, self.adjustment)
        return {"type": "ir.actions.act_window_close"}
