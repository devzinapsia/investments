import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, LockError, UserError, ValidationError
from odoo.fields import Command
from odoo.tools import format_date, formatLang

_logger = logging.getLogger(__name__)

SEQUENCE_CODE = "investment.term.deposit"
INSTRUMENT_TYPE = "investment_term_deposit.instrument_type_term_deposit"
MATURITY_ACTIVITY = "investment_term_deposit.mail_activity_type_maturity"
OPEN_STATES = ("active", "matured")
CLOSED_STATES = ("collected", "renewed")
# The terms of the certificate: only while it is a draft.
DRAFT_FIELDS = {
    "account_id", "currency_id", "capital", "start_date", "term_days", "maturity_date", "nominal_rate", "day_base",
    "interest", "deposit_type", "start_index",
}
# What the flow writes. Never accepted from the user.
FLOW_FIELDS = {"name", "state", "instrument_id", "purchase_operation_id", "sale_operation_id", "is_notified",
               "opening_interest", "opening_adjustment", "settled_adjustment", "settled_interest",
               "is_early", "renewed_from_id"}


class InvestmentTermDeposit(models.Model):
    """Term deposit at an institution.

    It works on top of the operations: it is constituted with a purchase and
    collected with a sale of an instrument of its own, of one unit whose price
    is the capital or the capital with its interest. The holding, the
    documents and the valuations are the ones of any investment, and two
    deposits are never averaged.
    """

    _name = "investment.term.deposit"
    _description = "Investment term deposit"
    _inherit = ["investment.record.mixin", "analytic.mixin", "mail.thread", "mail.activity.mixin"]
    _order = "maturity_date desc, id desc"
    _rec_names_search = ["name", "certificate"]
    _check_company_auto = True
    _fixed_field = False  # a draft can change its account; see write()

    name = fields.Char(string="Number", readonly=True, copy=False, index="trigram")
    state = fields.Selection(
        [("draft", "Draft"), ("active", "Active"), ("matured", "Matured"), ("collected", "Collected"),
         ("renewed", "Renewed"), ("cancelled", "Cancelled")],
        required=True, default="draft", readonly=True, copy=False, tracking=True, index=True,
    )
    account_id = fields.Many2one(
        "investment.account", required=True, index=True, ondelete="restrict", tracking=True,
        domain="[('company_id', 'in', allowed_company_ids)]",
    )
    partner_id = fields.Many2one(related="account_id.partner_id", store=True, string="Institution")
    company_id = fields.Many2one(related="account_id.company_id", store=True, index=True, precompute=True)
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    certificate = fields.Char(
        copy=False, tracking=True,
        help="Number the institution gives to the deposit. It cannot be repeated in the account.",
    )
    currency_id = fields.Many2one(
        "res.currency", required=True, default=lambda self: self.env.company.currency_id, tracking=True,
        help="Any currency with a bank journal in the account. Its official rate is always used.",
    )
    deposit_type = fields.Selection(
        [("traditional", "Traditional"), ("uva", "UVA")], string="Type", required=True, default="traditional",
        tracking=True, index=True,
        help="UVA: the capital is adjusted by the index, and the interest is calculated on it. Only in company currency.",
    )
    start_index = fields.Float(
        string="UVA at the constitution", digits=(16, 6), compute="_compute_start_index", store=True, readonly=False,
        copy=False, tracking=True, aggregator=None,
        help="Value of the date of the constitution. It is kept in the deposit: a later change of the index does not affect it.",
    )
    journal_id = fields.Many2one(
        "account.journal", string="Bank journal", compute="_compute_journal_id",
        help="The one of this currency in the account at the institution. The deposit is paid and collected with it.",
    )
    capital = fields.Monetary(required=True, tracking=True)
    start_date = fields.Date(
        string="Constitution date", required=True, default=fields.Date.context_today, copy=False, tracking=True)
    term_days = fields.Integer(string="Term in days", required=True, default=30, tracking=True)
    maturity_date = fields.Date(
        string="Maturity", compute="_compute_maturity_date", inverse="_inverse_maturity_date", store=True, copy=False,
        index=True, tracking=True,
    )
    nominal_rate = fields.Float(
        string="Nominal annual rate (%)", digits=(16, 4), required=True, tracking=True, aggregator="avg")
    day_base = fields.Integer(string="Days of the year", required=True, default=365, tracking=True, aggregator=None)
    interest = fields.Monetary(
        string="Interest at maturity", compute="_compute_interest", store=True, readonly=False, copy=False,
        tracking=True,
        help="Calculated with the rate and the term. It can be changed to match the certificate to the cent. In UVA it "
             "does not include the adjustment.",
    )
    maturity_amount = fields.Monetary(
        string="Amount at maturity", compute="_compute_maturity_amount", store=True,
        help="Capital and interest. In UVA it does not include the adjustment, which is only known at the maturity.")
    accrued_adjustment = fields.Monetary(
        string="UVA adjustment to date", compute="_compute_accrued_interest",
        help="Change of the capital up to today, or up to the maturity. It is booked by the valuations.",
    )
    is_index_missing = fields.Boolean(compute="_compute_accrued_interest")
    accrued_interest = fields.Monetary(
        string="Interest accrued to date", compute="_compute_accrued_interest",
        help="Part of the interest for the days elapsed. It is booked by the valuations.",
    )
    user_id = fields.Many2one(
        "res.users", string="Responsible", default=lambda self: self.env.user, tracking=True,
        domain="[('share', '=', False), ('company_ids', 'in', company_id)]",
        help="Receives the notice before the maturity.",
    )
    analytic_distribution = fields.Json(
        string="Analytic distribution", help="Applied to the charges and to the interest booked when it is collected.")
    instrument_id = fields.Many2one(
        "investment.instrument", readonly=True, copy=False, ondelete="restrict", index="btree_not_null")
    opening_interest = fields.Monetary(
        string="Interest at the cut-off date", readonly=True, copy=False,
        help="Accrued before the opening balance. It is not a result of the current period.",
    )
    opening_adjustment = fields.Monetary(
        string="UVA adjustment at the cut-off date", readonly=True, copy=False,
        help="Accrued before the opening balance. It is not a result of the current period.",
    )
    early_rate = fields.Float(
        string="Early cancellation rate (%)", digits=(16, 4), tracking=True, aggregator=None,
        help="Annual rate the institution pays if a term deposit in UVA is cancelled before its maturity. It replaces "
             "the adjustment and the interest.",
    )
    is_early = fields.Boolean(string="Cancelled before the maturity", readonly=True, copy=False, tracking=True)
    settled_adjustment = fields.Monetary(string="UVA adjustment collected", readonly=True, copy=False)
    settled_interest = fields.Monetary(string="Interest collected", readonly=True, copy=False)
    maturity_instruction = fields.Selection(
        [("collect", "Collect"), ("renew_capital", "Renew the capital"), ("renew_all", "Renew the capital and the interest")],
        string="At maturity", required=True, default="collect", tracking=True,
        help="What is proposed when it is renewed. Nothing is collected or renewed by itself.",
    )
    renewed_from_id = fields.Many2one(
        "investment.term.deposit", string="Renewed from", readonly=True, copy=False, ondelete="restrict", tracking=True)
    renewed_to_id = fields.Many2one(
        "investment.term.deposit", string="Renewed in", compute="_compute_renewed_to_id")
    is_opening = fields.Boolean(string="Opening balance", compute="_compute_is_opening", search="_search_is_opening")
    purchase_operation_id = fields.Many2one(
        "investment.operation", string="Constitution operation", readonly=True, copy=False, ondelete="restrict",
        index="btree_not_null",
    )
    sale_operation_id = fields.Many2one(
        "investment.operation", string="Collection operation", readonly=True, copy=False, ondelete="restrict",
        index="btree_not_null",
    )
    collection_date = fields.Date(related="sale_operation_id.trade_date", string="Collection date")
    can_register_payment = fields.Boolean(string="Can register payment", compute="_compute_can_register_payment")
    is_notified = fields.Boolean(string="Maturity notified", readonly=True, copy=False)

    _certificate_uniq = models.UniqueIndex(
        "(account_id, certificate) WHERE certificate IS NOT NULL AND state != 'cancelled'",
        "There is already a term deposit with this certificate in the account.",
    )
    _instrument_uniq = models.UniqueIndex(
        "(instrument_id) WHERE instrument_id IS NOT NULL", "Each term deposit has its own instrument.")
    _renewed_from_uniq = models.UniqueIndex(
        "(renewed_from_id) WHERE renewed_from_id IS NOT NULL AND state != 'cancelled'",
        "The term deposit has already been renewed.",
    )
    _values_positive = models.Constraint(
        "CHECK (capital > 0 AND term_days > 0 AND day_base > 0)",
        "The capital, the term and the days of the year must be greater than zero.",
    )
    _interest_not_negative = models.Constraint(
        "CHECK (nominal_rate >= 0 AND interest >= 0 AND COALESCE(early_rate, 0) >= 0)", "The rate and the interest cannot be negative.")

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------
    @api.depends("name", "certificate")
    def _compute_display_name(self):
        for deposit in self:
            deposit.display_name = " - ".join(filter(None, (deposit.name, deposit.certificate))) or _("Draft term deposit")

    @api.depends("account_id.journal_line_ids.journal_id", "account_id.journal_line_ids.currency_id", "currency_id")
    def _compute_journal_id(self):
        for deposit in self:
            deposit.journal_id = deposit.account_id.journal_line_ids.filtered(
                lambda line, currency=deposit.currency_id: line.currency_id == currency).journal_id[:1]

    @api.depends("start_date", "term_days")
    def _compute_maturity_date(self):
        for deposit in self:
            deposit.maturity_date = deposit.start_date and deposit.start_date + timedelta(days=deposit.term_days)

    def _inverse_maturity_date(self):
        for deposit in self:
            if deposit.start_date and deposit.maturity_date:
                deposit.term_days = (deposit.maturity_date - deposit.start_date).days

    @api.onchange("maturity_date")
    def _onchange_maturity_date(self):
        self._inverse_maturity_date()

    @api.depends("capital", "nominal_rate", "term_days", "day_base", "currency_id")
    def _compute_interest(self):
        """Simple interest."""
        for deposit in self:
            interest = 0.0
            if deposit.day_base > 0:
                interest = deposit.capital * deposit.nominal_rate / 100 * deposit.term_days / deposit.day_base
            deposit.interest = deposit.currency_id.round(interest) if deposit.currency_id else interest

    @api.depends("capital", "interest")
    def _compute_maturity_amount(self):
        for deposit in self:
            deposit.maturity_amount = deposit.capital + deposit.interest

    @api.depends("deposit_type", "start_date", "account_id")
    def _compute_start_index(self):
        for deposit in self:
            deposit.start_index = deposit._get_index(deposit.start_date) if deposit.deposit_type == "uva" else 0.0

    def _get_index(self, day):
        """UVA of the exact date, or zero if it is not loaded."""
        self.ensure_one()
        if not day:
            return 0.0
        return self.env["investment.index"]._get_value(self.company_id or self.env.company, "uva", day)

    @api.depends("interest", "start_date", "term_days", "state", "start_index", "settled_adjustment", "settled_interest")
    def _compute_accrued_interest(self):
        today = fields.Date.context_today(self)
        for deposit in self:
            amounts = deposit._get_amounts(today) if deposit.state in OPEN_STATES else (0.0, 0.0)
            if deposit.state in CLOSED_STATES:
                # Closed: what it earned does not depend on the index any more.
                amounts = deposit.settled_adjustment, deposit.settled_interest
            deposit.accrued_adjustment, deposit.accrued_interest = amounts or (0.0, 0.0)
            deposit.is_index_missing = amounts is None

    def _get_amounts(self, day):
        """What the deposit has earned up to a date: the adjustment of its
        capital and its interest. Every calculation uses it.

        :return: tuple, or None if the UVA of the date is not loaded: the one
            of another day is never used instead
        """
        self.ensure_one()
        if self.deposit_type != "uva":
            return 0.0, self._get_accrued_interest(day)
        day = min(max(day, self.start_date), self.maturity_date)
        index = self.start_index if day == self.start_date else self._get_index(day)
        if not index or not self.start_index:
            return None
        currency = self.currency_id
        capital = currency.round(self.capital * index / self.start_index)
        interest = capital * self.nominal_rate / 100 * (day - self.start_date).days / self.day_base
        return currency.round(capital - self.capital), currency.round(interest)

    def _get_booked_adjustment(self):
        """Part of the adjustment that is already in the accounting."""
        self.ensure_one()
        # sudo: only the amounts booked for this deposit.
        lines = self.env["investment.valuation.line"].sudo().search([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id),
            ("valuation_id.state", "=", "confirmed")])
        return self.currency_id.round(self.opening_adjustment + sum(lines.mapped("index_result")))

    def _raise_missing_index(self, day):
        raise UserError(_(
            "There is no UVA for %(date)s. Load it in Prices > UVA and CER indexes, or enter the amounts by hand.",
            date=format_date(self.env, day)))

    def _get_accrued_interest(self, day):
        """Part of the interest of the certificate for the days elapsed.
        Nothing is accrued after the maturity."""
        self.ensure_one()
        elapsed = min(max((day - self.start_date).days, 0), self.term_days)
        return self.currency_id.round(self.interest * elapsed / self.term_days)

    @api.depends("purchase_operation_id.can_register_payment", "sale_operation_id.can_register_payment")
    def _compute_can_register_payment(self):
        for deposit in self:
            deposit.can_register_payment = bool(deposit._get_payable_operation())

    @api.depends("state")
    def _compute_renewed_to_id(self):
        renewals = {
            deposit.renewed_from_id.id: deposit.id for deposit in self.search([
                ("renewed_from_id", "in", self.ids), ("state", "!=", "cancelled")])}
        for deposit in self:
            deposit.renewed_to_id = renewals.get(deposit._origin.id, False)

    @api.depends("purchase_operation_id.operation_type")
    def _compute_is_opening(self):
        for deposit in self:
            deposit.is_opening = deposit.purchase_operation_id.operation_type == "opening"

    def _search_is_opening(self, operator, value):
        if operator != "in":
            return NotImplemented
        return [("purchase_operation_id.operation_type", "=", "opening")]

    def _get_payable_operation(self):
        return (self.purchase_operation_id | self.sale_operation_id).filtered("can_register_payment")[:1]

    # ------------------------------------------------------------------
    # Protection of the values
    # ------------------------------------------------------------------
    @api.constrains("deposit_type", "currency_id", "company_id")
    def _check_uva_currency(self):
        if any(deposit.deposit_type == "uva" and deposit.currency_id != deposit.company_currency_id for deposit in self):
            raise ValidationError(_("The term deposits in UVA are only in the currency of the company."))

    @api.onchange("deposit_type")
    def _onchange_deposit_type(self):
        if self.deposit_type == "uva":
            self.currency_id = self.company_currency_id or self.env.company.currency_id

    @api.constrains("user_id", "company_id")
    def _check_responsible(self):
        for deposit in self:
            # sudo: only the companies of the responsible.
            if deposit.user_id and deposit.company_id not in deposit.user_id.sudo().company_ids:
                raise ValidationError(_(
                    "%(user)s has no access to the company of the term deposit.", user=deposit.user_id.name))

    @api.model
    def _normalize_vals(self, vals):
        if "certificate" in vals:
            vals["certificate"] = (vals["certificate"] or "").strip() or False

    @api.model_create_multi
    def create(self, vals_list):
        clean_list = []
        for vals in vals_list:
            vals = dict(vals)
            if vals.pop("state", "draft") != "draft" or any(vals.get(name) for name in FLOW_FIELDS):
                raise AccessError(_("The state and the operations are set by the term deposit itself."))
            # Explicit values, so default_* context keys and user defaults do not reach them.
            vals.update(dict.fromkeys(FLOW_FIELDS, False), state="draft")
            self._normalize_vals(vals)
            clean_list.append(vals)
        return super().create(clean_list)

    def write(self, vals):
        vals = dict(vals)
        self._normalize_vals(vals)
        if not self.env.su and FLOW_FIELDS & set(vals):
            raise AccessError(_("The state and the operations are set by the term deposit itself."))
        if DRAFT_FIELDS & set(vals) and any(deposit.state != "draft" for deposit in self):
            raise UserError(_("Only draft term deposits can be changed. Cancel it and register it again."))
        if {"certificate", "analytic_distribution", "early_rate", "maturity_instruction"} & set(vals) and any(
                deposit.state not in ("draft", *OPEN_STATES) for deposit in self):
            raise UserError(_("Collected, renewed and cancelled term deposits cannot be changed."))
        result = super().write(vals)
        if "account_id" in vals:
            # Record rules are checked before a write, not on its result.
            if not self.env.su:
                self.check_access("write")
            self._check_company()
        if "certificate" in vals:
            for deposit in self.filtered("instrument_id"):
                # sudo: the instrument is only changed by its term deposit.
                deposit.instrument_id.sudo().name = deposit._get_instrument_name()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if any(deposit.state != "draft" for deposit in self):
            raise UserError(_("Only draft term deposits can be deleted."))

    def _check_accountant(self):
        self.check_access("write")
        if not self.env.su and not self.env.user.has_group("investment_portfolio.group_investment_accountant"):
            raise AccessError(_("Only accountants can collect, cancel or load the opening balance of term deposits."))

    def _lock_deposit(self, states):
        """Lock it, so it cannot be constituted or collected twice."""
        self.ensure_one()
        self.flush_recordset()
        try:
            self.lock_for_update(allow_referencing=True)
        except LockError as error:
            raise UserError(_("Another user is working on this term deposit. Try again in a moment.")) from error
        self.invalidate_recordset(["state"])
        if self.state not in states:
            raise UserError(_("%(deposit)s is not in the right state for this action.", deposit=self.display_name))

    # ------------------------------------------------------------------
    # Constitution
    # ------------------------------------------------------------------
    def action_constitute(self):
        self.check_access("write")
        for deposit in self.sorted(lambda item: (item.start_date, item.id)):
            deposit.with_company(deposit.company_id)._constitute()

    def _constitute(self, operation_type="buy", date=None, **vals):
        self._lock_deposit(("draft",))
        self._check_company()
        self._check_journal()
        self._check_start_index()
        deposit = self._get_flow_record()
        deposit.name = self._next_name()
        deposit.instrument_id = deposit._create_instrument()
        deposit.purchase_operation_id = deposit._create_operation(
            operation_type, date or self.start_date, self.capital, **vals)
        deposit.purchase_operation_id._confirm()
        deposit.state = self._get_open_state()

    def _check_start_index(self):
        if self.deposit_type != "uva":
            return
        if not self.start_index:
            # It may have been loaded after the draft.
            self.start_index = self._get_index(self.start_date)
        if self.start_index <= 0:
            raise UserError(_(
                "There is no UVA for %(date)s, the constitution date. Load it in Prices > UVA and CER indexes, or enter it in the deposit.",
                date=format_date(self.env, self.start_date)))

    def _load_opening(self, date, interest, rate, without_entry=False, adjustment=0.0):
        """The deposit was already in force when the module started to be used:
        it enters at its book value of the cut-off date, without bill."""
        self.ensure_one()
        # The operation is created with sudo: its own check does not apply.
        self._check_accountant()
        self._check_opening_values(date, interest, rate, adjustment)
        rate = 1.0 if self.currency_id == self.company_currency_id else rate
        interest, adjustment = self.currency_id.round(interest), self.currency_id.round(adjustment)
        self._lock_deposit(("draft",))
        self._get_flow_record().write({"opening_interest": interest, "opening_adjustment": adjustment})
        self.with_company(self.company_id)._constitute(
            "opening", date, acquisition_date=self.start_date, rate=rate, opening_without_entry=without_entry,
            opening_book_value=self.company_currency_id.round((self.capital + adjustment + interest) * rate))

    def _get_official_rate(self, date):
        """Official rate of the date, or zero if there is none."""
        self.ensure_one()
        return self.env["investment.operation"].new({
            "account_id": self.account_id.id, "currency_id": self.currency_id.id, "trade_date": date,
        })._get_official_rate()[0]

    def _check_opening_values(self, date, interest, rate, adjustment=0.0):
        if not date or date < self.start_date or date > fields.Date.context_today(self):
            raise UserError(_("The cut-off date must be between the constitution date and today."))
        if self.deposit_type == "uva":
            self._check_start_index()
            self._check_uva_amounts(date, adjustment, interest)
        elif adjustment:
            raise UserError(_("Only the term deposits in UVA have an adjustment."))
        elif interest < 0 or self.currency_id.compare_amounts(interest, self.interest) > 0:
            raise UserError(_("The interest at the cut-off date cannot be negative nor exceed the interest at maturity."))
        if self.currency_id != self.company_currency_id and rate <= 0:
            raise UserError(_(
                "There is no official rate for %(currency)s on %(date)s. Load it in Accounting.",
                currency=self.currency_id.name, date=format_date(self.env, date),
            ))

    def _get_flow_record(self):
        """The number, the instrument and the operations are only written by
        the flow, with sudo after checking the rights on the deposit. The
        context comes from the browser: its default_* keys could set the rate."""
        return self.with_env(self.env["investment.operation"]._get_clean_env(self.company_id))

    def _get_open_state(self):
        return "matured" if self.maturity_date <= fields.Date.context_today(self) else "active"

    def _check_journal(self):
        """The journals are created in Accounting, never here."""
        if not self.journal_id:
            raise UserError(_(
                "%(account)s has no bank journal in %(currency)s. Create the journal in Accounting and select it in "
                "the account at the institution.",
                account=self.account_id.display_name, currency=self.currency_id.name,
            ))

    def _next_name(self):
        # sudo: users have no rights on sequences. One per company, created
        # the first time it is needed.
        Sequence = self.env["ir.sequence"].sudo().with_company(self.company_id)
        if not Sequence.search_count([("code", "=", SEQUENCE_CODE), ("company_id", "=", self.company_id.id)], limit=1):
            Sequence.create({
                "name": "Investment term deposits", "code": SEQUENCE_CODE, "company_id": self.company_id.id,
                "prefix": "PF/%(range_year)s/", "padding": 5, "use_date_range": True,
            })
        return Sequence.next_by_code(SEQUENCE_CODE, sequence_date=self.start_date)

    def _get_instrument_name(self):
        return _("Term deposit %(number)s", number=self.certificate or self.name)

    def _create_instrument(self):
        instrument_type = self.env.ref(INSTRUMENT_TYPE, raise_if_not_found=False)
        if not instrument_type:
            raise UserError(_("The instrument type of the term deposits does not exist. Update the module."))
        return self.env["investment.instrument"].create({
            "name": self._get_instrument_name(), "type_id": instrument_type.id, "currency_id": self.currency_id.id,
            "company_id": self.company_id.id, "price_base": 1.0, "is_managed": True,
        })

    def _check_uva_amounts(self, date, adjustment, interest):
        """The amounts can be corrected, but a missing index is never taken as
        a capital without adjustment, nor as a deposit without interest."""
        is_incomplete = not adjustment or (not interest and self.nominal_rate)
        if is_incomplete and self._get_amounts(date) is None:
            self._raise_missing_index(min(date, self.maturity_date))
        if interest < 0 or self.capital + adjustment <= 0:
            raise UserError(_("The interest cannot be negative, and the adjusted capital must be greater than zero."))

    def _create_operation(self, operation_type, date, amount, charges=(), **vals):
        """Draft operation of the deposit: one unit at the whole amount."""
        operation = self.env["investment.operation"].create({
            "operation_type": operation_type, "account_id": self.account_id.id, "instrument_id": self.instrument_id.id,
            "trade_date": date, "quantity": 1.0, "price": amount, "currency_id": self.currency_id.id,
            "analytic_distribution": self.analytic_distribution,
            "charge_ids": [Command.create(charge) for charge in charges], **vals,
        })
        if operation.rate <= 0:
            raise UserError(_(
                "There is no official rate for %(currency)s on %(date)s. Load it in Accounting.",
                currency=self.currency_id.name, date=format_date(self.env, date),
            ))
        return operation

    def _check_operation(self, operation):
        """Only the operations of the deposit can move its instrument."""
        self.ensure_one()
        expected = {
            "buy": (self.purchase_operation_id, self.capital), "opening": (self.purchase_operation_id, self.capital),
            "sell": (self.sale_operation_id, self._get_settled_amount()),
        }
        own, amount = expected.get(operation.operation_type, (operation.browse(), 0.0))
        if (own != operation or operation.account_id != self.account_id or operation.currency_id != self.currency_id
                or operation.quantity != 1 or self.currency_id.compare_amounts(operation.gross_amount, amount)):
            raise UserError(_(
                "%(instrument)s is only used by its term deposit: constitute it or collect it from there.",
                instrument=self.instrument_id.display_name,
            ))

    # ------------------------------------------------------------------
    # Collection
    # ------------------------------------------------------------------
    def _get_default_collection_date(self):
        """The maturity, or today if the deposit was already valued, or
        loaded as an opening balance, after it."""
        self.ensure_one()
        # sudo: only the date of the last valuation of the holding.
        valuation = self.env["investment.cost.pool"].sudo().search([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id),
        ], limit=1).last_valuation_id
        # sudo: only the date of the operation of the deposit.
        opening_date = self.purchase_operation_id.sudo().trade_date
        if valuation and valuation.date >= self.maturity_date or opening_date and opening_date > self.maturity_date:
            return fields.Date.context_today(self)
        return self.maturity_date

    def _get_settled_amount(self):
        return self.capital + self.settled_adjustment + self.settled_interest

    def _get_early_interest(self, date, rate):
        """What the institution pays before the maturity: simple interest on
        the original capital, for the days elapsed."""
        self.ensure_one()
        elapsed = max((date - self.start_date).days, 0)
        return self.currency_id.round(self.capital * rate / 100 * elapsed / self.day_base)

    def _cancel_early(self, date, interest, rate, charges=()):
        """Sale before the maturity, for the capital and the interest of the
        early cancellation. What was accrued in excess is reversed.

        :param interest: as the institution paid it
        """
        self._lock_deposit(OPEN_STATES)
        self._check_journal()
        if self.deposit_type != "uva":
            raise UserError(_("Only the term deposits in UVA can be cancelled before their maturity."))
        if not self.start_date < date < self.maturity_date:
            raise UserError(_("The date must be after the constitution and before the maturity: from then on, collect it."))
        if interest < 0 or rate < 0:
            raise UserError(_("The rate and the interest cannot be negative."))
        self._settle(date, 0.0, interest, charges, is_early=True, early_rate=rate)

    def _collect(self, date, charges=(), adjustment=0.0, interest=0.0):
        """Sale for the capital with what it earned.

        :param charges: values of the charges, e.g. the withholdings
        :param adjustment: only in UVA, as the institution paid it
        :param interest: only in UVA. The one of the others is in the certificate
        """
        self._lock_deposit(OPEN_STATES)
        self._check_journal()
        if date < self.maturity_date:
            raise UserError(_(
                "%(deposit)s matures on %(date)s: it cannot be collected before.",
                deposit=self.display_name, date=format_date(self.env, self.maturity_date),
            ))
        if self.deposit_type == "uva":
            self._check_uva_amounts(self.maturity_date, adjustment, interest)
        else:
            adjustment, interest = self._get_amounts(self.maturity_date)
        self._settle(date, adjustment, interest, charges)

    def _settle(self, date, adjustment, interest, charges, **vals):
        """Close the deposit, after the checks of each case."""
        deposit = self._get_flow_record()
        deposit.write({
            "settled_adjustment": self.currency_id.round(adjustment), "settled_interest": self.currency_id.round(interest),
            **vals})
        deposit.sale_operation_id = deposit._create_operation("sell", date, deposit._get_settled_amount(), charges)
        deposit.sale_operation_id._confirm()
        deposit.state = "collected"
        deposit.activity_feedback([MATURITY_ACTIVITY])

    # ------------------------------------------------------------------
    # Renewal
    # ------------------------------------------------------------------
    def _get_renewal_capital(self, renewal_type, adjustment, interest, charges):
        """Capital proposed for the next deposit. In UVA the capital is the
        adjusted one."""
        self.ensure_one()
        capital = self.capital + adjustment
        if renewal_type == "renew_all":
            capital += interest - charges
        return self.currency_id.round(capital)

    def _renew(self, date, terms, charges=(), adjustment=0.0, interest=0.0):
        """Collect the deposit and constitute the next one, with the same date.

        :param terms: values of the new deposit: capital, term, rate...
        :return: the new deposit
        """
        if terms["capital"] <= 0 or terms["term_days"] <= 0 or terms["nominal_rate"] < 0 or terms.get("interest", 0) < 0:
            raise UserError(_("Enter the capital, the term and the rate of the new term deposit."))
        self._collect(date, charges, adjustment=adjustment, interest=interest)
        flow = self._get_flow_record()
        # With the rights of the user, but without the context of the browser.
        renewal = self.with_env(self.env(context=flow.env.context)).create({
            "account_id": self.account_id.id, "currency_id": self.currency_id.id, "deposit_type": self.deposit_type,
            "start_date": date, "day_base": self.day_base, "user_id": self.user_id.id,
            "analytic_distribution": self.analytic_distribution, "maturity_instruction": self.maturity_instruction, **terms,
        })
        renewal._get_flow_record().renewed_from_id = flow
        renewal._constitute()
        flow.state = "renewed"
        renewal._reconcile_renewal()
        return renewal

    def _get_renewal_moves(self):
        """Credit note of the old deposit, documents of its charges and
        withholdings, and bill of the new one. The first and the last always
        exist."""
        self.ensure_one()
        sale = self.renewed_from_id.sale_operation_id
        return sale.asset_move_id, sale.charge_move_id | sale.withholding_move_id, self.purchase_operation_id.asset_move_id

    @api.model
    def _get_payable_lines(self, moves):
        return moves.line_ids.filtered(lambda line: line.display_type == "payment_term")

    def _is_renewal_pending(self):
        """The documents are not compensated yet: paying them now would move
        more than the difference through the bank. The bill of the
        withholdings may be waiting for its number."""
        if not self.renewed_from_id:
            return False
        credit, charge, bill = self._get_renewal_moves()
        return "draft" in (credit | charge | bill).mapped("state")

    def _reconcile_renewal(self):
        """Compensate the documents that are posted, so only what goes through
        the bank is left. Running it again changes nothing."""
        if not self:
            return
        renewal = self._get_flow_record()
        operations = renewal.renewed_from_id.sale_operation_id | renewal.purchase_operation_id
        if len(operations) != 2 or any(operation.state not in ("confirmed", "settled") for operation in operations):
            return
        credit, charge, bill = renewal._get_renewal_moves()
        if len(self._get_payable_lines(credit | charge | bill).account_id) > 1:
            raise UserError(_(
                "The documents of the renewal have different payable accounts, so they cannot be compensated. Collect "
                "the term deposit and constitute the new one apart."))
        if operations._get_unreconciled_payments():
            return
        # The withholdings first: the difference is left in one document.
        for move in (*charge, bill):
            lines = self._get_payable_lines(credit | move).filtered(
                lambda line: line.parent_state == "posted" and not line.reconciled)
            if lines.move_id == credit | move:
                lines.reconcile()

    def _undo_renewal_reconciliation(self):
        """Only what the renewal compensated. A payment is left, so it stops
        the cancellation of its document."""
        credit, charge, bill = self._get_flow_record()._get_renewal_moves()
        lines = self._get_payable_lines(credit | charge | bill)
        (lines.matched_debit_ids | lines.matched_credit_ids).filtered(
            lambda partial: partial.debit_move_id in lines and partial.credit_move_id in lines).unlink()

    # ------------------------------------------------------------------
    # Cancellation
    # ------------------------------------------------------------------
    def action_cancel_collection(self):
        self._check_accountant()
        for deposit in self:
            if deposit.state not in CLOSED_STATES:
                raise UserError(_("%(deposit)s is not in the right state for this action.", deposit=deposit.display_name))
            deposit.sale_operation_id.action_cancel()

    def action_cancel(self):
        self._check_accountant()
        for deposit in self:
            if deposit.state not in OPEN_STATES:
                raise UserError(_("%(deposit)s is not in the right state for this action.", deposit=deposit.display_name))
            deposit.purchase_operation_id.action_cancel()

    def _before_operation_cancelled(self, operation):
        """The renewal is undone from its end: first the new deposit."""
        self.ensure_one()
        # sudo: the rights on the operation were already checked.
        deposit = self.sudo()
        if operation == deposit.sale_operation_id and deposit.renewed_to_id:
            raise UserError(_(
                "%(deposit)s was renewed in %(renewal)s. Cancel that term deposit first.",
                deposit=deposit.display_name, renewal=deposit.renewed_to_id.display_name))
        if operation == deposit.purchase_operation_id and deposit.renewed_from_id:
            deposit._undo_renewal_reconciliation()

    def _on_operation_cancelled(self, operation):
        """The operation can also be cancelled from its own form."""
        self.ensure_one()
        # sudo: the state follows an operation that was cancelled after its checks.
        deposit = self.sudo()
        if operation == deposit.sale_operation_id:
            deposit.write({
                "sale_operation_id": False, "state": deposit._get_open_state(), "is_notified": False,
                "settled_adjustment": 0.0, "settled_interest": 0.0, "is_early": False,
            })
        elif operation == deposit.purchase_operation_id:
            deposit.state = "cancelled"
            # Its collection is still in force.
            deposit.renewed_from_id.state = "collected"
            deposit.activity_unlink([MATURITY_ACTIVITY])

    # ------------------------------------------------------------------
    # Maturity
    # ------------------------------------------------------------------
    @api.model
    def _cron_check_maturity(self):
        """Mark the matured deposits and notify the ones close to it. Running
        it again changes nothing."""
        # sudo: the state and the notice are only written by the flow, for
        # every company. It is not public: only the scheduled action calls it.
        self = self.sudo()
        today = fields.Date.context_today(self)
        self.search([("state", "=", "active"), ("maturity_date", "<=", today)]).state = "matured"
        for company, deposits in self.search([
            ("state", "in", OPEN_STATES), ("is_notified", "=", False),
        ]).grouped("company_id").items():
            limit = today + timedelta(days=company.investment_deposit_notice_days)
            for deposit in deposits.filtered(lambda item, limit=limit: item.maturity_date <= limit):
                deposit._notify_maturity()

    def _notify_maturity(self):
        self.ensure_one()
        user = self.user_id if self.user_id.active else self.env["res.users"]
        if not user:
            return
        try:
            with self.env.cr.savepoint():
                self.activity_schedule(
                    MATURITY_ACTIVITY, date_deadline=self.maturity_date, user_id=user.id,
                    summary=self.with_context(lang=user.lang)._get_notice_summary())
                self.is_notified = True
        except (UserError, AccessError):
            # One responsible without access must not stop the others.
            _logger.warning("Investment term deposit %s: the maturity could not be notified", self.id)

    def _prepare_due_date(self):
        """See ``res.company._get_investment_due_dates``."""
        self.ensure_one()
        is_done = self.state in ("collected", "renewed")
        amount = self.sale_operation_id.gross_amount if is_done else self.maturity_amount
        values = {
            "deposit": self.certificate or self.name, "institution": self.partner_id.name,
            "amount": formatLang(self.env, amount, currency_obj=self.currency_id)}
        if self.state == "renewed":
            title = _("Renewed: term deposit %(deposit)s, %(institution)s, %(amount)s", **values)
        elif is_done:
            title = _("Collected: term deposit %(deposit)s, %(institution)s, %(amount)s", **values)
        elif self.deposit_type == "uva":
            title = _("Maturity of the term deposit %(deposit)s, %(institution)s, %(amount)s plus the UVA adjustment", **values)
        else:
            title = _("Maturity of the term deposit %(deposit)s, %(institution)s, %(amount)s", **values)

        def _format(value):
            return formatLang(self.env, value, currency_obj=self.currency_id)

        lines = [_("Capital: %(amount)s", amount=_format(self.capital))]
        if is_done:
            if self.settled_adjustment:
                lines.append(_("Adjustment: %(amount)s", amount=_format(self.settled_adjustment)))
            lines.append(_("Interest: %(amount)s", amount=_format(self.settled_interest)))
        else:
            lines.append(_("Interest at maturity: %(amount)s", amount=_format(self.interest)))
        return {
            "key": "deposit-%s" % self.id, "record": self, "date": self.maturity_date, "title": title, "lines": lines,
            "is_done": is_done}

    def _get_notice_summary(self):
        return _("Maturity of the term deposit %(deposit)s", deposit=self.display_name)

    # ------------------------------------------------------------------
    # Screens
    # ------------------------------------------------------------------
    def action_register_payment(self):
        self.ensure_one()
        self.check_access("read")
        operation = self._get_payable_operation()
        if not operation:
            raise UserError(_("%(deposit)s has nothing to pay or collect.", deposit=self.display_name))
        return operation.action_register_payment()

    def action_open_operations(self):
        self.ensure_one()
        self.check_access("read")
        return {
            "type": "ir.actions.act_window",
            "name": _("Operations of %(deposit)s", deposit=self.display_name),
            "res_model": "investment.operation",
            "view_mode": "list,form",
            "domain": [("instrument_id", "=", self.instrument_id.id)],
            "context": {"create": False},
        }
