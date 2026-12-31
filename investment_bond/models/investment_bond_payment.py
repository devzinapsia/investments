from bisect import bisect_right
from datetime import timedelta
from itertools import accumulate

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, format_date, formatLang

from odoo.addons.investment_portfolio.fields import Quantity

# Digits of the amounts for each 100 nominals.
AMOUNT_DIGITS = 6
LOGGED_FIELDS = ("payment_date", "record_date", "nominal_rate", "income_amount", "amortization_amount", "index_date")


class InvestmentBondPayment(models.Model):
    """One payment of the schedule of a bond, for each 100 original nominals."""

    _name = "investment.bond.payment"
    _description = "Investment bond payment"
    _inherit = ["investment.record.mixin"]
    _fixed_field = "instrument_id"
    _order = "instrument_id, payment_date, id"
    _rec_name = "payment_date"
    _rec_names_search = ["instrument_id"]

    instrument_id = fields.Many2one(
        "investment.instrument", string="Bond", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one(related="instrument_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="instrument_id.currency_id", store=True)
    payment_date = fields.Date(string="Payment date", required=True)
    record_date = fields.Date(
        string="Record date",
        help="Who holds the bond at the end of this day receives the payment. If empty, the day before the payment.",
    )
    index_date = fields.Date(
        string="Index date",
        help="Date of the index that adjusts this payment. If empty, the business days before that the bond says.")
    used_index_date = fields.Date(
        string="Index date used", compute="_compute_used_index_date", help="Only in bonds with an adjustment index.")
    nominal_rate = fields.Float(string="Annual rate (%)", digits=(16, 6), help="Only informative.")
    income_amount = fields.Float(
        string="Income", digits=(16, AMOUNT_DIGITS), help="Interest paid for each 100 original nominals.")
    amortization_amount = fields.Float(
        string="Amortization", digits=(16, AMOUNT_DIGITS), help="Capital paid back for each 100 original nominals.")
    residual_after = fields.Float(
        string="Residual value after", digits=(16, AMOUNT_DIGITS), compute="_compute_residual_after",
        help="Capital still to be paid back after this payment, for each 100 original nominals.",
    )

    collection_ids = fields.One2many("investment.bond.collection", "payment_id", string="Collections")
    # What the active company has to do with it: the bond can be shared.
    status = fields.Selection(
        [("none", "Not in portfolio"), ("upcoming", "Upcoming"), ("overdue", "To collect"), ("draft", "Draft collection"),
         ("collected", "Collected")],
        compute="_compute_status", search="_search_status",
        help="To collect: the payment date has come and the collection was not registered.",
    )
    collection_id = fields.Many2one(
        "investment.bond.collection", string="Collection", compute="_compute_status")
    held_quantity = Quantity(
        string="Nominals", digits=(16, 6), compute="_compute_status",
        help="The ones of the company at the record date, or today if it has not come yet.")
    estimated_amount = fields.Monetary(
        string="Amount", compute="_compute_status",
        help="Income and amortization of those nominals, without withholdings. Once collected, what was registered.")
    is_unadjusted = fields.Boolean(
        string="Without adjustment", compute="_compute_status",
        help="The index of its date is not loaded yet: the amount is shown without the adjustment.")

    _date_uniq = models.Constraint(
        "UNIQUE (instrument_id, payment_date)", "The bond already has a payment on that date.")
    _amounts_positive = models.Constraint(
        "CHECK (income_amount >= 0 AND amortization_amount >= 0 AND nominal_rate >= 0 "
        "AND COALESCE(income_amount, 0) + COALESCE(amortization_amount, 0) > 0)",
        "Each payment needs an income or an amortization, and none can be negative.",
    )
    _record_date_before = models.Constraint(
        "CHECK (record_date <= payment_date)", "The record date cannot be after the payment.")
    _index_date_before = models.Constraint(
        "CHECK (index_date <= payment_date)", "The index date cannot be after the payment.")

    @api.depends("payment_date", "amortization_amount", "instrument_id.payment_ids.payment_date",
                 "instrument_id.payment_ids.amortization_amount")
    def _compute_residual_after(self):
        for payment in self:
            before = payment.instrument_id.payment_ids.filtered(
                lambda item, day=payment.payment_date: item.payment_date and day and item.payment_date <= day)
            payment.residual_after = 100 - sum(before.mapped("amortization_amount"))

    @api.depends("instrument_id", "payment_date")
    def _compute_display_name(self):
        for payment in self:
            payment.display_name = _(
                "%(bond)s, %(date)s", bond=payment.instrument_id.ticker or payment.instrument_id.name,
                date=format_date(self.env, payment.payment_date))

    @api.depends("payment_date", "index_date", "instrument_id.adjustment_index", "instrument_id.index_lag_days")
    def _compute_used_index_date(self):
        for payment in self:
            payment.used_index_date = payment._get_index_date()

    def _get_index_date(self):
        """Always calculated, so the holidays loaded later count."""
        self.ensure_one()
        if not self.instrument_id.adjustment_index or not self.payment_date:
            return False
        return self.index_date or self.instrument_id._get_index_date(self.payment_date)

    def _get_index_ratio(self, company):
        """See ``investment.instrument._get_index_ratio``."""
        self.ensure_one()
        return self.instrument_id._get_index_ratio(company, self._get_index_date())

    # ------------------------------------------------------------------
    # What corresponds to each company
    # ------------------------------------------------------------------
    def _get_record_date(self):
        self.ensure_one()
        return self.record_date or self.payment_date and self.payment_date - timedelta(days=1)

    def _get_held(self, company):
        """Nominals of the company at the end of each record date.

        :return: dict {payment: dict {account id: nominals}}, only with holding
        """
        Pool = self.env["investment.cost.pool"]
        # sudo: only the nominals, of the company given by the caller.
        Ledger = self.env["investment.ledger"].sudo()
        domain = [
            ("company_id", "=", company.id), ("instrument_id", "in", self.instrument_id._origin.ids),
            ("account_id", "!=", False), ("quantity", "!=", 0)]
        # The opening balances apart: from when they count depends on the payment.
        openings = {}
        for instrument, account, operation, quantity in Ledger._read_group(
                [*domain, ("operation_id.operation_type", "=", "opening")],
                ["instrument_id", "account_id", "operation_id"], ["quantity:sum"]):
            openings.setdefault(instrument.id, []).append((account.id, operation, quantity))
        groups = Ledger._read_group(
            [*domain, ("operation_id.operation_type", "!=", "opening")],
            ["instrument_id", "account_id", "date:day"], ["quantity:sum"])
        movements = {}
        for instrument, account, day, quantity in groups:
            movements.setdefault(instrument.id, {}).setdefault(account.id, []).append((day, quantity))
        balances = {
            instrument: {
                account: ([day for day, _quantity in sorted(items)],
                          list(accumulate(quantity for _day, quantity in sorted(items))))
                for account, items in accounts.items()}
            for instrument, accounts in movements.items()}
        result = {}
        for payment in self.filtered("payment_date"):
            held, bond, record_date = {}, payment.instrument_id._origin.id, payment._get_record_date()
            for account, (days, totals) in balances.get(bond, {}).items():
                index = bisect_right(days, record_date)
                held[account] = totals[index - 1] if index else 0.0
            for account, operation, quantity in openings.get(bond, []):
                if operation._get_entitlement_date(payment.payment_date) <= record_date:
                    held[account] = held.get(account, 0.0) + quantity
            held = {
                account: Pool._round_quantity(quantity) for account, quantity in held.items()
                if Pool._compare_quantity(quantity, 0) > 0}
            if held:
                result[payment] = held
        return result

    @api.depends("payment_date", "record_date", "income_amount", "amortization_amount", "instrument_id", "collection_ids.state",
                 "index_date", "instrument_id.adjustment_index", "instrument_id.index_base_value", "instrument_id.index_lag_days")
    @api.depends_context("company")
    def _compute_status(self):
        company, today = self.env.company, fields.Date.context_today(self)
        held = self._get_held(company)
        collections = self.env["investment.bond.collection"].search([
            ("payment_id", "in", self._origin.ids), ("company_id", "=", company.id), ("state", "!=", "cancelled")])
        by_payment = {collection.payment_id: collection for collection in collections}
        for payment in self:
            collection = by_payment.get(payment._origin, collections.browse())
            quantity = sum(held.get(payment, {}).values())
            ratio = payment._get_index_ratio(company) if quantity else 1.0
            is_unadjusted = ratio is None
            amount = payment.currency_id.round(
                quantity * (payment.income_amount + payment.amortization_amount) * (ratio or 1.0) / 100
            ) if payment.currency_id else 0.0
            if collection.state == "confirmed":
                status, quantity = "collected", sum(collection.line_ids.mapped("quantity"))
                amount = collection.income_amount + collection.amortization_amount
                is_unadjusted = False
            elif collection:
                status = "draft"
            elif not quantity:
                status = "none"
            else:
                status = "overdue" if payment.payment_date <= today else "upcoming"
            payment.update({
                "status": status, "collection_id": collection.id, "held_quantity": quantity, "estimated_amount": amount,
                "is_unadjusted": is_unadjusted})

    def _search_status(self, operator, value):
        if operator != "in":
            return NotImplemented
        bonds = self.env["investment.instrument"]._get_portfolio_bonds(self.env.company)
        known = self.search([("instrument_id", "in", bonds.ids)])
        found = known.filtered(lambda payment: payment.status in value).ids
        if "none" in value:
            others = known.filtered(lambda payment: payment.status not in value).ids
            return [("id", "not in", others)]
        return [("id", "in", found)]

    def _get_amortization_ratio(self):
        """Part of the capital still outstanding that this payment returns.
        Always from the schedule, not from what the institution paid."""
        self.ensure_one()
        if float_compare(self.amortization_amount, 0, precision_digits=AMOUNT_DIGITS) <= 0:
            return 0.0
        if float_compare(self.residual_after, 0, precision_digits=AMOUNT_DIGITS) <= 0:
            return 1.0
        return self.amortization_amount / (self.residual_after + self.amortization_amount)

    def _get_flow(self, start, quantity):
        """Years from a date and amount for some nominals, to calculate a rate."""
        self.ensure_one()
        return (self.payment_date - start).days / 365, quantity * (self.income_amount + self.amortization_amount) / 100

    def _prepare_due_date(self):
        """See ``res.company._get_investment_due_dates``. By its date: a
        schedule that is loaded again has other rows for the same payments."""
        self.ensure_one()
        is_done = self.status == "collected"

        def _format(amount):
            return formatLang(self.env, amount, currency_obj=self.currency_id)

        values = {"bond": self.instrument_id.display_name, "amount": _format(self.estimated_amount)}
        lines = [_("Nominals: %(quantity)s", quantity=formatLang(self.env, self.held_quantity, digits=2))]
        if is_done:
            title = _("Collected: %(bond)s, %(amount)s", **values)
            lines.append(_("Withholdings and charges: %(amount)s", amount=_format(self.collection_id.charges_amount)))
        else:
            ratio = self._get_index_ratio(self.env.company) or 1.0
            title = _("Payment of %(bond)s, %(amount)s", **values)
            if self.is_unadjusted:
                title = _("Payment of %(bond)s, %(amount)s plus CER", **values)
            lines += [
                _("Income: %(amount)s", amount=_format(self.held_quantity * self.income_amount * ratio / 100)),
                _("Amortization: %(amount)s", amount=_format(self.held_quantity * self.amortization_amount * ratio / 100)),
                _("Estimated, without withholdings.")]
            if self.is_unadjusted:
                lines.append(_("Without the adjustment: the CER of %(date)s is not loaded yet.",
                               date=format_date(self.env, self._get_index_date())))
        return {
            "key": "bond-%s-%s" % (self.instrument_id.id, self.payment_date), "record": self.instrument_id,
            "date": self.payment_date, "title": title, "lines": lines, "is_done": is_done}

    def _drop_notices(self, company=None):
        # sudo: the notices are only written by the flow, of the given company
        # or, if the payment changes, of every one.
        domain = [("payment_id", "in", self.ids)]
        if company:
            domain.append(("company_id", "=", company.id))
        self.env["investment.bond.notice"].sudo().search(domain)._drop()

    def action_collect(self):
        """Open the collection of the active company, or prepare its draft."""
        self.ensure_one()
        self.check_access("read")
        collection = self.collection_id
        if not collection:
            collection = self.env["investment.bond.collection"].create({
                "payment_id": self.id, "company_id": self.env.company.id})
        return {
            "type": "ir.actions.act_window", "res_model": collection._name, "res_id": collection.id,
            "view_mode": "form", "views": [(False, "form")],
        }

    # ------------------------------------------------------------------
    # Rows with a collection
    # ------------------------------------------------------------------
    def _check_not_collected(self):
        """The amortizations before a collected payment set its part of the
        capital: nothing up to its date can change."""
        limits = self.instrument_id._get_collected_dates()
        for payment in self:
            limit = limits.get(payment.instrument_id)
            if limit and payment.payment_date and payment.payment_date <= limit:
                raise UserError(_(
                    "%(bond)s has a collection of %(date)s: the payments up to that date cannot be changed. Cancel it, or "
                    "delete it if it is a draft.",
                    bond=payment.instrument_id.display_name, date=format_date(self.env, limit)))

    @api.constrains("instrument_id")
    def _check_bond(self):
        if any(payment.instrument_id.type_id.behavior != "bond" for payment in self):
            raise ValidationError(_("Only bonds have a schedule of payments."))

    @api.constrains("payment_date")
    def _check_issue_date(self):
        self.instrument_id._check_bond_dates()

    # ------------------------------------------------------------------
    # History, in the chatter of the bond
    # ------------------------------------------------------------------
    def _describe(self):
        self.ensure_one()
        return _(
            "%(date)s: income %(income)s, amortization %(amortization)s", date=format_date(self.env, self.payment_date),
            income=f"{self.income_amount:.{AMOUNT_DIGITS}f}", amortization=f"{self.amortization_amount:.{AMOUNT_DIGITS}f}")

    def _log(self, title):
        for instrument, payments in self.grouped("instrument_id").items():
            instrument.message_post(body=Markup("<p>%s</p><ul>%s</ul>") % (
                title, Markup("").join(Markup("<li>%s</li>") % payment._describe() for payment in payments)))

    @api.model_create_multi
    def create(self, vals_list):
        payments = super().create(vals_list)
        payments._check_not_collected()
        payments._log(_("Payments added to the schedule"))
        return payments

    def write(self, vals):
        names = [name for name in LOGGED_FIELDS if name in vals]
        if names:
            self._check_not_collected()
        old = {payment: ([payment[name] for name in names], payment._describe()) for payment in self}
        result = super().write(vals)
        if names:
            # Again: the new date can be before a collection.
            self._check_not_collected()
        if {"payment_date", "record_date"} & set(names):
            self._drop_notices()
        for payment, (values, text) in old.items():
            changes = [
                Markup("<li>%s: %s → %s</li>") % (
                    payment._fields[name]._description_string(self.env), before or "-", payment[name] or "-")
                for name, before in zip(names, values)
                if (float_compare(before, payment[name], precision_digits=AMOUNT_DIGITS)
                    if isinstance(before, float) else before != payment[name])
            ]
            if changes:
                payment.instrument_id.message_post(body=Markup("<p>%s</p><p>%s</p><ul>%s</ul>") % (
                    _("Payment of the schedule changed"), text, Markup("").join(changes)))
        return result

    def unlink(self):
        self._check_not_collected()
        self._drop_notices()
        self._log(_("Payments removed from the schedule"))
        return super().unlink()
