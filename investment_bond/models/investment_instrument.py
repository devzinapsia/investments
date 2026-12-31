from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, format_date

from .investment_bond_payment import AMOUNT_DIGITS

DAY_BASES = [("30_360", "30/360"), ("act_365", "Actual/365"), ("act_360", "Actual/360")]
# The schedule and the prices are for each 100 original nominals.
PRICE_BASE = 100
MAX_LAG_DAYS = 60
# How far ahead a payment warns that the holidays of its year are missing.
HOLIDAY_NOTICE_DAYS = 60


class InvestmentInstrumentType(models.Model):
    _inherit = "investment.instrument.type"

    behavior = fields.Selection(selection_add=[("bond", "Bond")], ondelete={"bond": "set default"})

    @api.onchange("behavior")
    def _onchange_behavior(self):
        if self.behavior == "bond":
            self.price_base = PRICE_BASE

    @api.constrains("behavior", "price_base")
    def _check_bond_price_base(self):
        if any(item.behavior == "bond" and item.price_base != PRICE_BASE for item in self):
            raise ValidationError(_("The price base of the bonds is always 100."))

    def write(self, vals):
        if "behavior" in vals:
            changed = self.filtered(
                lambda item: item.behavior != vals["behavior"] and "bond" in (item.behavior, vals["behavior"]))
            # sudo: only to know if there are any, in any company.
            if changed and self.env["investment.instrument"].sudo().with_context(active_test=False).search_count(
                    [("type_id", "in", changed.ids)], limit=1):
                raise UserError(_("The behavior of a type with instruments cannot be changed to or from bond."))
        return super().write(vals)


class InvestmentInstrument(models.Model):
    _inherit = "investment.instrument"

    issuer = fields.Char(index=True, tracking=True, help="Who issued the bond and has to pay it.")
    issue_date = fields.Date(
        string="Issue date", tracking=True, help="The interest of the first payment accrues from this date.")
    maturity_date = fields.Date(
        string="Maturity", compute="_compute_maturity_date", store=True, readonly=False, index=True, tracking=True,
        help="The date of the last payment of the schedule. Without a schedule, enter it by hand.",
    )
    day_base = fields.Selection(
        DAY_BASES, string="Day base", default="30_360", required=True, tracking=True,
        help="How the days are counted for the accrued interest and to generate the schedule.",
    )
    adjustment_index = fields.Selection(
        [("cer", "CER")], string="Adjustment", tracking=True, index="btree_not_null",
        help="Index that adjusts the capital and the income of the bond. Empty if it has none. Only in company currency.")
    index_base_value = fields.Float(
        string="Base index", digits=(16, 6), tracking=True,
        help="Value of the index at the issue, as the terms of the bond say. Every amount is multiplied by the index of its "
             "date over this one.")
    index_base_date = fields.Date(
        string="Date of the base index", tracking=True, help="Only to propose its value, if that date is loaded.")
    index_lag_days = fields.Integer(
        string="Business days before", default=10, required=True, tracking=True,
        help="Which index each date uses: the one of these business days before. Each bond can have its own terms.")
    index_ratio = fields.Float(
        string="Current coefficient", digits=(16, 6), compute="_compute_bond_values",
        help="Index of today, with the days before of the bond, over the base index.")
    is_index_missing = fields.Boolean(string="Index missing", compute="_compute_bond_values")
    missing_holiday_years = fields.Char(string="Years without holidays", compute="_compute_missing_holiday_years")
    payment_ids = fields.One2many("investment.bond.payment", "instrument_id", string="Schedule")

    _index_lag_days_range = models.Constraint(
        "CHECK (index_lag_days BETWEEN 0 AND 60)", "The business days before must be between 0 and 60.")
    _index_base_value_positive = models.Constraint(
        "CHECK (index_base_value >= 0)", "The base index cannot be negative.")
    is_schedule_complete = fields.Boolean(
        string="Complete schedule", compute="_compute_is_schedule_complete", store=True,
        help="The amortizations of the schedule add up to 100.",
    )
    residual_value = fields.Float(
        string="Residual value", digits=(16, AMOUNT_DIGITS), compute="_compute_bond_values",
        help="Capital not paid back yet, for each 100 original nominals. Always without adjustment.",
    )
    accrued_interest = fields.Float(
        string="Accrued interest", digits=(16, AMOUNT_DIGITS), compute="_compute_bond_values",
        help="Part of the next income for the days elapsed, for each 100 original nominals. With its adjustment, if the bond "
             "has one.",
    )
    technical_value = fields.Float(
        string="Technical value", digits=(16, AMOUNT_DIGITS), compute="_compute_bond_values",
        help="Residual value plus accrued interest. With its adjustment, if the bond has one.",
    )
    parity = fields.Float(
        string="% parity", digits=(16, 2), compute="_compute_bond_values",
        help="Current price over the technical value. A price in other currency is converted with the dollar of the bond.",
    )
    has_residual_value = fields.Boolean(string="Has residual value", compute="_compute_bond_values")
    has_technical_value = fields.Boolean(string="Has technical value", compute="_compute_bond_values")
    has_parity = fields.Boolean(string="Has parity", compute="_compute_bond_values")
    has_holding = fields.Boolean(string="In portfolio", compute="_compute_has_holding", search="_search_has_holding")

    has_pending_payments = fields.Boolean(string="Payments to collect", compute="_compute_has_pending_payments")

    @api.depends("payment_ids.payment_date", "payment_ids.record_date")
    @api.depends_context("company")
    def _compute_has_pending_payments(self):
        pending = self._get_pending_payments(self.env.company, fields.Date.context_today(self)).instrument_id
        for instrument in self:
            instrument.has_pending_payments = instrument in pending

    @api.onchange("type_id")
    def _onchange_type_id(self):
        super()._onchange_type_id()
        if self.type_id.behavior == "bond":
            self.price_base = PRICE_BASE

    @api.depends("payment_ids.payment_date")
    def _compute_maturity_date(self):
        for instrument in self:
            dates = [day for day in instrument.payment_ids.mapped("payment_date") if day]
            instrument.maturity_date = max(dates) if dates else instrument.maturity_date

    @api.depends("payment_ids.amortization_amount")
    def _compute_is_schedule_complete(self):
        for instrument in self:
            instrument.is_schedule_complete = instrument._is_total_complete(
                instrument.payment_ids.mapped("amortization_amount"))

    @api.model
    def _is_total_complete(self, amortizations):
        return not float_compare(sum(amortizations), 100, precision_digits=AMOUNT_DIGITS)

    @api.depends("payment_ids.payment_date", "payment_ids.income_amount", "payment_ids.amortization_amount",
                 "issue_date", "day_base", "currency_id", "current_price_id", "adjustment_index", "index_base_value",
                 "index_lag_days")
    @api.depends_context("company")
    def _compute_bond_values(self):
        day, Report = fields.Date.context_today(self), self.env["investment.position.report"]
        bonds = self._get_bond_values(day)
        for instrument in self:
            values = bonds.get(instrument, {})
            residual, interest, technical = (values.get(name) for name in ("residual", "interest", "technical"))
            parity = Report._get_parity(
                instrument._origin, instrument.current_price_id, technical, instrument.company_id or self.env.company, day)
            instrument.update({
                "residual_value": residual, "accrued_interest": interest, "technical_value": technical, "parity": parity,
                "has_residual_value": residual is not None, "has_technical_value": technical is not None,
                "has_parity": parity is not None,
                "index_ratio": values.get("ratio"),
                "is_index_missing": bool(instrument.adjustment_index and not instrument._get_index_ratio(
                    self.env.company, instrument._get_index_date(day))),
            })

    @api.depends("adjustment_index", "index_lag_days", "issue_date", "index_base_value", "payment_ids.payment_date",
                 "payment_ids.index_date")
    def _compute_missing_holiday_years(self):
        Holiday, today = self.env["investment.holiday"], fields.Date.context_today(self)
        for instrument in self:
            years = []
            if instrument.adjustment_index:
                periods = [(instrument._get_index_date(today), today)]
                periods += [
                    (payment._get_index_date(), payment.payment_date) for payment in instrument.payment_ids
                    if payment.payment_date and not payment.index_date
                    and today <= payment.payment_date <= today + timedelta(days=HOLIDAY_NOTICE_DAYS)]
                if instrument.issue_date and not instrument.index_base_value:
                    periods.append((instrument._get_index_date(instrument.issue_date), instrument.issue_date))
                years = Holiday._get_missing_years(periods)
            instrument.missing_holiday_years = ", ".join(map(str, years))

    # ------------------------------------------------------------------
    # Index
    # ------------------------------------------------------------------
    @api.onchange("adjustment_index", "issue_date", "index_lag_days")
    def _onchange_index_base_date(self):
        if self.adjustment_index and self.issue_date and 0 <= self.index_lag_days <= MAX_LAG_DAYS:
            # Without the holidays of that year it could be other day, and the
            # base index changes every amount: it is not proposed.
            day = self._get_index_date(self.issue_date)
            is_known = not self.env["investment.holiday"]._get_missing_years([(day, self.issue_date)])
            self.index_base_date = day if is_known else False
            self._onchange_index_base_value()

    @api.onchange("index_base_date")
    def _onchange_index_base_value(self):
        if self.adjustment_index and self.index_base_date and not self.index_base_value:
            self.index_base_value = self._get_index_value(self.env.company, self.index_base_date)

    def _get_index_date(self, day):
        """Date of the index that adjusts the bond on a date."""
        self.ensure_one()
        return self.env["investment.holiday"]._go_back(day, self.index_lag_days)

    def _get_day_index_date(self, day):
        """The same, but the date of a payment can be other one."""
        self.ensure_one()
        payment = self.payment_ids.filtered(lambda item: item.payment_date == day)
        return payment._get_index_date() if payment else self._get_index_date(day)

    def _get_missing_index_years(self, day):
        """Years without holidays, if they decide the index of a date."""
        periods = []
        for bond in self.filtered("adjustment_index"):
            payment = bond.payment_ids.filtered(lambda item: item.payment_date == day)
            if not payment.index_date:
                periods.append((bond._get_index_date(day), day))
        return ", ".join(map(str, self.env["investment.holiday"]._get_missing_years(periods)))

    def _get_index_value(self, company, index_date):
        return self.env["investment.index"]._get_value(company, self.adjustment_index, index_date)

    def _get_index_ratio(self, company, index_date):
        """What the amounts of the schedule are multiplied by.

        :return: 1 without adjustment, or None if the index is not loaded
        """
        self.ensure_one()
        if not self.adjustment_index:
            return 1.0
        value = self._get_index_value(company, index_date)
        return value / self.index_base_value if value and self.index_base_value else None

    def _check_index_loaded(self, company, index_date):
        if self._get_index_ratio(company, index_date) is not None:
            return
        if not self.index_base_value:
            raise UserError(_("%(bond)s has no base index. Enter it in the bond.", bond=self.display_name))
        raise UserError(_(
            "There is no CER for %(date)s, the one that adjusts %(bond)s. Load it in Prices > UVA and CER indexes.",
            date=format_date(self.env, index_date), bond=self.display_name))

    @api.constrains("adjustment_index", "currency_id", "company_id", "type_id")
    def _check_adjustment_index(self):
        for instrument in self.filtered("adjustment_index"):
            if instrument.type_id.behavior != "bond":
                raise ValidationError(_("Only bonds have an adjustment index."))
            if instrument.currency_id != (instrument.company_id or self.env.company).currency_id:
                raise ValidationError(_("The bonds adjusted by CER are only in company currency."))

    @api.depends_context("company", "allowed_company_ids")
    def _compute_has_holding(self):
        held = self.env["investment.cost.pool"].search([
            ("instrument_id", "in", self._origin.ids), ("quantity", "!=", 0)]).instrument_id
        for instrument in self:
            instrument.has_holding = instrument._origin in held

    def _search_has_holding(self, operator, value):
        if operator != "in":
            return NotImplemented
        held = self.env["investment.cost.pool"].search([("quantity", "!=", 0)]).instrument_id
        return [("id", "in" if True in value else "not in", held.ids)]

    # ------------------------------------------------------------------
    # Checks
    # ------------------------------------------------------------------
    @api.constrains("type_id", "price_base")
    def _check_bond_price_base(self):
        if any(item.type_id.behavior == "bond" and item.price_base != PRICE_BASE for item in self):
            raise ValidationError(_("The price base of the bonds is always 100."))

    @api.constrains("payment_ids", "type_id")
    def _check_bond_schedule(self):
        for instrument in self.filtered("payment_ids"):
            if instrument.type_id.behavior != "bond":
                raise ValidationError(_("Only bonds have a schedule of payments."))
            total = sum(instrument.payment_ids.mapped("amortization_amount"))
            if float_compare(total, 100, precision_digits=AMOUNT_DIGITS) > 0:
                raise ValidationError(_(
                    "The amortizations add up to %(total)s: they cannot be more than 100.", total=f"{total:.{AMOUNT_DIGITS}f}"))

    @api.constrains("issue_date", "maturity_date")
    def _check_bond_dates(self):
        for instrument in self:
            dates = instrument.payment_ids.mapped("payment_date")
            if dates and instrument.maturity_date != max(dates):
                raise ValidationError(_("The maturity is the date of the last payment of the schedule."))
            first = min(dates) if dates else instrument.maturity_date
            if instrument.issue_date and first and first <= instrument.issue_date:
                raise ValidationError(_("The payments and the maturity must be after the issue date."))

    def write(self, vals):
        if "type_id" in vals:
            behavior = self.env["investment.instrument.type"].browse(vals["type_id"]).behavior
            changed = self.filtered(
                lambda item: item.type_id.behavior != behavior and "bond" in (item.type_id.behavior, behavior))
            # sudo: only to know if there are any, in any company.
            if changed and self.env["investment.operation"].sudo().search_count(
                    [("instrument_id", "in", changed.ids), ("state", "!=", "draft")], limit=1):
                raise UserError(_("An instrument with operations cannot become a bond, nor stop being one."))
        if "adjustment_index" in vals:
            changed = self.filtered(lambda item: item.adjustment_index != (vals["adjustment_index"] or False))
            # sudo: only to know if there are any, in any company.
            if changed and self.env["investment.cost.pool"].sudo().search_count([
                    ("instrument_id", "in", changed.ids), ("measurement_method", "=", "amortized_cost")], limit=1):
                raise UserError(_("The adjustment cannot be changed: the bond has operations at amortized cost."))
        return super().write(vals)

    # ------------------------------------------------------------------
    # Schedule
    # ------------------------------------------------------------------
    def _check_schedule_access(self):
        """Who can load a whole schedule: the same who edit the bond."""
        self.ensure_one()
        self.check_access("write")
        if self.type_id.behavior != "bond":
            raise UserError(_("Only bonds have a schedule of payments."))

    def _replace_schedule(self, vals_list):
        """Load a complete schedule instead of the current one."""
        self._check_schedule_access()
        vals_list = list(vals_list)
        if not self._is_total_complete(vals["amortization_amount"] for vals in vals_list):
            raise UserError(self._get_total_message(vals["amortization_amount"] for vals in vals_list))
        limit = self._get_collected_dates().get(self)
        if limit:
            vals_list = self._skip_collected(vals_list, limit)
        self.payment_ids.filtered(lambda item: not limit or item.payment_date > limit).unlink()
        self.env["investment.bond.payment"].create([{**vals, "instrument_id": self.id} for vals in vals_list])

    def _skip_collected(self, vals_list, limit):
        """The new schedule must have the same payments up to the last
        collection. They are kept, and only the later ones are replaced."""
        # Without the rate, which is only informative.
        fields_list = ("income_amount", "amortization_amount")

        def _key(day, record_date, amounts):
            return day, record_date or False, *(round(amount or 0.0, AMOUNT_DIGITS) for amount in amounts)

        current = {
            _key(item.payment_date, item.record_date, [item[name] for name in fields_list])
            for item in self.payment_ids if item.payment_date <= limit}
        new = {
            _key(vals["payment_date"], vals.get("record_date"), [vals.get(name) for name in fields_list])
            for vals in vals_list if vals["payment_date"] <= limit}
        used = {item.payment_date: item._get_index_date() for item in self.payment_ids}
        # Empty is not a change: the older files do not have that column.
        is_index_changed = self.adjustment_index and any(
            vals.get("index_date") and vals["index_date"] != used.get(vals["payment_date"])
            for vals in vals_list if vals["payment_date"] <= limit)
        if current != new or is_index_changed:
            raise UserError(_(
                "%(bond)s has a collection of %(date)s: the payments up to that date must be the same as in the current "
                "schedule.", bond=self.display_name, date=format_date(self.env, limit)))
        return [vals for vals in vals_list if vals["payment_date"] > limit]

    # ------------------------------------------------------------------
    # Collections
    # ------------------------------------------------------------------
    def _get_collected_dates(self):
        """Date of the last payment with a collection, in any company."""
        # sudo: the schedule can be shared. Only the date is used.
        groups = self.env["investment.bond.collection"].sudo()._read_group([
            ("payment_id", "!=", False), ("instrument_id", "in", self.ids), ("state", "!=", "cancelled"),
        ], ["instrument_id"], ["payment_date:max"])
        return {self.browse(instrument.id): day for instrument, day in groups}

    @api.model
    def _get_portfolio_bonds(self, company):
        """Bonds the company has or had."""
        # sudo: only which ones, of the company given by the caller.
        used = self.env["investment.cost.pool"].sudo().search([
            ("company_id", "=", company.id), ("instrument_id.type_id.behavior", "=", "bond")])
        return self.browse(used.instrument_id.ids)

    def _get_remaining_capital(self, acquisition_date, day):
        """Part of the capital outstanding at the purchase that was still to
        be paid back at a later date: 1 if nothing was amortized in between.
        A purchase after a record date does not receive that payment."""
        self.ensure_one()
        remaining = 1.0
        for payment in self.payment_ids.filtered(
                lambda item: item.payment_date and item.payment_date <= day and item._get_record_date() >= acquisition_date):
            remaining *= 1 - payment._get_amortization_ratio()
        return remaining

    def _is_matured(self, day):
        self.ensure_one()
        if self.payment_ids and not self.is_schedule_complete:
            # The maturity is only the last payment loaded so far.
            return False
        return bool(self.maturity_date and self.maturity_date <= day)

    def _get_pending_payments(self, company, day):
        """Payments up to a date that the company has to collect and has not
        registered. The only rule: it is used by the operations, the
        valuations and the notices."""
        bonds = self.filtered(lambda item: item.type_id.behavior == "bond")
        payments = bonds.payment_ids.filtered(lambda item: item.payment_date and item.payment_date <= day)
        if not payments:
            return payments
        # sudo: only which ones are registered, of the company of the caller.
        done = self.env["investment.bond.collection"].sudo().search([
            ("company_id", "=", company.id), ("payment_id", "in", payments.ids), ("state", "=", "confirmed")])
        payments = payments.filtered(lambda item: item.id not in done.payment_id.ids)
        held = payments._get_held(company)
        return payments.filtered(lambda item: item in held)

    def action_collect_payment(self):
        """Collect the oldest payment the active company has pending."""
        self.ensure_one()
        self.check_access("read")
        pending = self._get_pending_payments(self.env.company, fields.Date.context_today(self)).sorted("payment_date")
        if not pending:
            raise UserError(_("%(bond)s has no payments to collect.", bond=self.display_name))
        return pending[0].action_collect()

    def action_open_payments(self):
        self.ensure_one()
        self.check_access("read")
        action = self.env["ir.actions.actions"]._for_xml_id("investment_bond.action_investment_bond_payment")
        action.update(domain=[("instrument_id", "=", self.id)], context={})
        return action

    @api.model
    def _get_total_message(self, amortizations):
        return _("The amortizations must add up to 100, and they add up to %(total)s.",
                 total=f"{sum(amortizations):.{AMOUNT_DIGITS}f}")

    @api.model
    def _count_days(self, start, end, day_base):
        """Days between two dates. 30/360 is the European one: the 31st counts as the 30th."""
        if day_base != "30_360":
            return (end - start).days
        return 360 * (end.year - start.year) + 30 * (end.month - start.month) + min(end.day, 30) - min(start.day, 30)

    def _get_bond_values(self, day):
        """Values for each 100 original nominals, in the currency of the bond.
        A payment counts from its own date on, collected or not. The residual
        value is never adjusted: it is the part of the capital outstanding.

        :return: dict {bond: dict with residual, interest, technical and the
            ratio of the index}, without what cannot be known
        """
        result = {}
        for bond in self.filtered(lambda item: item.type_id.behavior == "bond" and item.is_schedule_complete):
            payments = bond.payment_ids.filtered("payment_date").sorted("payment_date")
            paid = payments.filtered(lambda item: item.payment_date <= day)
            # A payment that is only amortization does not start a new period.
            last_income = paid.filtered("income_amount")[-1:]
            following = (payments - paid).filtered("income_amount")[:1]
            residual = 100 - sum(paid.mapped("amortization_amount"))
            result[bond] = {"residual": residual}
            ratio = bond._get_index_ratio(self.env.company, bond._get_index_date(day))
            if ratio is None:
                continue
            result[bond]["ratio"] = ratio
            interest = bond._get_accrued_interest(last_income.payment_date or bond.issue_date, day, following)
            if interest is not None:
                result[bond].update(interest=interest * ratio, technical=(residual + interest) * ratio)
        return result

    def _get_accrued_interest(self, start, day, payment):
        """Part of the income of ``payment`` accrued since ``start``."""
        if not payment:
            return 0.0
        if not start or day < start:
            return None
        total = self._count_days(start, payment.payment_date, self.day_base)
        if total <= 0:
            return None
        return payment.income_amount * self._count_days(start, day, self.day_base) / total
