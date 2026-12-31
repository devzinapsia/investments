from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class InvestmentTermDepositCollect(models.TransientModel):
    """Collection of a term deposit, at its maturity or before, or its renewal.

    The deposit comes from the browser: its values are read with the rights of
    the user, so the ones of another company are never shown.
    """

    _name = "investment.term.deposit.collect"
    _description = "Investment term deposit collection"

    deposit_id = fields.Many2one("investment.term.deposit", string="Term deposit", required=True, ondelete="cascade")
    company_id = fields.Many2one(related="deposit_id.company_id", related_sudo=False)
    currency_id = fields.Many2one(related="deposit_id.currency_id", related_sudo=False)
    maturity_date = fields.Date(related="deposit_id.maturity_date", related_sudo=False)
    date = fields.Date(
        string="Collection date", required=True, compute="_compute_date", compute_sudo=False, store=True, readonly=False,
        precompute=True,
        help="The maturity, or the date of the credit in the bank. It must be after the last valuation.",
    )
    capital = fields.Monetary(related="deposit_id.capital", related_sudo=False)
    deposit_type = fields.Selection(related="deposit_id.deposit_type", related_sudo=False)
    is_early = fields.Boolean(string="Before the maturity")
    early_rate = fields.Float(
        string="Early cancellation rate (%)", digits=(16, 4), compute="_compute_early_rate", compute_sudo=False, store=True,
        readonly=False, precompute=True,
        help="Annual rate of the certificate for this case. It is calculated on the original capital, without adjustment.",
    )
    adjustment = fields.Monetary(
        string="UVA adjustment", compute="_compute_amounts", compute_sudo=False, store=True, readonly=False, precompute=True,
        help="Up to the maturity. It can be changed to match what the institution paid.",
    )
    interest = fields.Monetary(
        compute="_compute_amounts", compute_sudo=False, store=True, readonly=False, precompute=True,
        help="Up to the maturity. In UVA it can be changed to match what the institution paid.",
    )
    is_index_missing = fields.Boolean(compute="_compute_is_index_missing", compute_sudo=False)
    maturity_amount = fields.Monetary(
        string="Amount to collect", compute="_compute_maturity_amount", compute_sudo=False)
    is_renewal = fields.Boolean(string="Renewal")
    renewal_type = fields.Selection(
        [("renew_capital", "Capital"), ("renew_all", "Capital and interest")], string="Renew",
        compute="_compute_new_terms", compute_sudo=False, store=True, readonly=False, precompute=True,
        help="Capital and interest: net of the withholdings and charges.",
    )
    new_capital = fields.Monetary(
        string="New capital", compute="_compute_new_capital", compute_sudo=False, store=True, readonly=False, precompute=True,
        help="It can be changed. The difference is collected or paid through the bank.",
    )
    new_term_days = fields.Integer(
        string="New term in days", compute="_compute_new_terms", compute_sudo=False, store=True, readonly=False,
        precompute=True)
    new_maturity_date = fields.Date(string="New maturity", compute="_compute_new_maturity_date")
    new_rate = fields.Float(
        string="New nominal annual rate (%)", digits=(16, 4), compute="_compute_new_terms", compute_sudo=False,
        store=True, readonly=False, precompute=True)
    new_interest = fields.Monetary(
        string="New interest at maturity", compute="_compute_new_interest", compute_sudo=False, store=True,
        readonly=False, precompute=True, help="It can be changed to match the certificate to the cent.")
    new_start_index = fields.Float(
        string="UVA at the renewal", digits=(16, 6), compute="_compute_new_start_index", compute_sudo=False, store=True,
        readonly=False, precompute=True)
    new_certificate = fields.Char(string="New certificate")
    amount_to_collect = fields.Monetary(
        string="Left to collect", compute="_compute_difference", help="Without the taxes of the charges.")
    amount_to_pay = fields.Monetary(
        string="Left to pay", compute="_compute_difference", help="Without the taxes of the charges.")
    line_ids = fields.One2many("investment.term.deposit.collect.line", "collect_id", string="Withholdings and charges")
    charge_product_ids = fields.Many2many(
        "product.product", string="Available charge products", compute="_compute_charge_product_ids")

    @api.depends("deposit_id", "is_early", "is_renewal")
    def _compute_date(self):
        for wizard in self:
            if wizard.is_renewal:
                # Also the constitution date of the new one: never moved to today.
                wizard.date = wizard.deposit_id.maturity_date
            elif wizard.is_early:
                # It can be registered late, once matured.
                wizard.date = min(fields.Date.context_today(wizard), wizard.deposit_id.maturity_date - timedelta(days=1)) \
                    if wizard.deposit_id else False
            else:
                wizard.date = wizard.deposit_id._get_default_collection_date() if wizard.deposit_id else False

    @api.depends("deposit_id")
    def _compute_early_rate(self):
        for wizard in self:
            wizard.early_rate = wizard.deposit_id.early_rate

    @api.depends("deposit_id", "is_early", "early_rate", "date")
    def _compute_amounts(self):
        for wizard in self:
            deposit = wizard.deposit_id
            if wizard.is_early:
                wizard.adjustment = 0.0
                wizard.interest = (
                    deposit._get_early_interest(wizard.date, wizard.early_rate) if deposit and wizard.date else 0.0)
                continue
            wizard.adjustment, wizard.interest = (
                deposit and deposit._get_amounts(deposit.maturity_date) or (0.0, 0.0))

    @api.depends("deposit_id", "is_early")
    def _compute_is_index_missing(self):
        for wizard in self:
            deposit = wizard.deposit_id
            wizard.is_index_missing = bool(deposit) and not wizard.is_early and deposit._get_amounts(deposit.maturity_date) is None

    @api.depends("capital", "adjustment", "interest")
    def _compute_maturity_amount(self):
        for wizard in self:
            wizard.maturity_amount = wizard.capital + wizard.adjustment + wizard.interest

    @api.depends("deposit_id")
    def _compute_new_terms(self):
        for wizard in self:
            deposit = wizard.deposit_id
            wizard.renewal_type = "renew_all" if deposit.maturity_instruction == "renew_all" else "renew_capital"
            wizard.new_term_days = deposit.term_days
            wizard.new_rate = deposit.nominal_rate

    @api.depends("deposit_id", "renewal_type", "adjustment", "interest", "line_ids.amount")
    def _compute_new_capital(self):
        for wizard in self:
            deposit = wizard.deposit_id
            wizard.new_capital = deposit and deposit._get_renewal_capital(
                wizard.renewal_type, wizard.adjustment, wizard.interest, sum(wizard.line_ids.mapped("amount")))

    @api.depends("date", "new_term_days")
    def _compute_new_maturity_date(self):
        for wizard in self:
            wizard.new_maturity_date = wizard.date and wizard.date + timedelta(days=wizard.new_term_days)

    @api.depends("new_capital", "new_rate", "new_term_days", "deposit_id")
    def _compute_new_interest(self):
        for wizard in self:
            deposit = wizard.deposit_id
            wizard.new_interest = deposit and deposit.currency_id.round(
                wizard.new_capital * wizard.new_rate / 100 * wizard.new_term_days / deposit.day_base)

    @api.depends("deposit_id", "date")
    def _compute_new_start_index(self):
        for wizard in self:
            deposit = wizard.deposit_id
            wizard.new_start_index = deposit._get_index(wizard.date) if deposit.deposit_type == "uva" else 0.0

    @api.depends("maturity_amount", "new_capital", "line_ids.amount")
    def _compute_difference(self):
        for wizard in self:
            difference = wizard.maturity_amount - sum(wizard.line_ids.mapped("amount")) - wizard.new_capital
            wizard.amount_to_collect = max(difference, 0.0)
            wizard.amount_to_pay = max(-difference, 0.0)

    @api.depends("deposit_id")
    def _compute_charge_product_ids(self):
        for wizard in self:
            profile = wizard.deposit_id.instrument_id and wizard.deposit_id.instrument_id._get_effective_parameter(
                "profile_id", wizard.company_id)[0]
            wizard.charge_product_ids = profile.charge_product_ids if profile else False

    def action_collect(self):
        self.ensure_one()
        # The deposit comes from the browser: its rights are checked here.
        deposit = self.deposit_id
        deposit._check_accountant()
        if any(line.amount <= 0 for line in self.line_ids):
            raise UserError(_("The withholdings and charges must be greater than zero."))
        charges = [{"product_id": line.product_id.id, "amount": line.amount} for line in self.line_ids]
        deposit = deposit.with_company(deposit.company_id)
        with deposit._log_rejection("collect"):
            if self.is_renewal:
                return self._renew(deposit, charges)
            if self.is_early:
                deposit._cancel_early(self.date, self.interest, self.early_rate, charges)
            else:
                deposit._collect(self.date, charges, adjustment=self.adjustment, interest=self.interest)
        return {"type": "ir.actions.act_window_close"}

    def _renew(self, deposit, charges):
        if self.is_early:
            raise UserError(_("A term deposit is only renewed at its maturity."))
        terms = {
            "capital": self.new_capital, "term_days": self.new_term_days, "nominal_rate": self.new_rate,
            "certificate": self.new_certificate,
        }
        if deposit.deposit_type == "uva":
            terms["start_index"] = self.new_start_index
        else:
            terms["interest"] = self.new_interest
        renewal = deposit._renew(self.date, terms, charges, adjustment=self.adjustment, interest=self.interest)
        return {
            "type": "ir.actions.act_window", "res_model": renewal._name, "view_mode": "form", "res_id": renewal.id,
        }


class InvestmentTermDepositCollectLine(models.TransientModel):
    _name = "investment.term.deposit.collect.line"
    _description = "Investment term deposit collection line"

    collect_id = fields.Many2one("investment.term.deposit.collect", required=True, ondelete="cascade")
    currency_id = fields.Many2one(related="collect_id.currency_id")
    product_id = fields.Many2one("product.product", string="Product", required=True, ondelete="cascade")
    amount = fields.Monetary(required=True, help="Amount without VAT.")
