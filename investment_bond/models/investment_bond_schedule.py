from calendar import monthrange

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command
from odoo.tools import float_round

from .investment_bond_payment import AMOUNT_DIGITS

MAX_PAYMENTS = 600
FREQUENCIES = [("1", "Monthly"), ("2", "Every two months"), ("3", "Quarterly"), ("6", "Half-yearly"), ("12", "Yearly")]


def _is_month_end(day):
    return day.day == monthrange(day.year, day.month)[1]


class InvestmentBondSchedule(models.TransientModel):
    """Proposes the payments of a bond. Nothing changes until they are saved."""

    _name = "investment.bond.schedule"
    _description = "Investment bond schedule generator"

    instrument_id = fields.Many2one("investment.instrument", string="Bond", required=True, ondelete="cascade")
    issue_date = fields.Date(related="instrument_id.issue_date")
    day_base = fields.Selection(related="instrument_id.day_base")
    adjustment_index = fields.Selection(related="instrument_id.adjustment_index")
    current_count = fields.Integer(string="Current payments", compute="_compute_current_count")
    first_date = fields.Date(string="First payment", required=True)
    frequency = fields.Selection(FREQUENCIES, required=True, default="6")
    payment_count = fields.Integer(string="Number of payments", required=True, default=1)
    nominal_rate = fields.Float(
        string="Annual rate (%)", digits=(16, 6),
        help="With zero there is no income. If the rate changes over time, correct it in the rows.",
    )
    amortization_type = fields.Selection(
        [("maturity", "All at maturity"), ("installments", "Equal installments")], string="Amortization",
        required=True, default="maturity",
    )
    installment_count = fields.Integer(
        string="Number of installments", default=1, help="The last payments of the schedule.")
    line_ids = fields.One2many("investment.bond.schedule.line", "schedule_id", string="Payments")
    total_amortization = fields.Float(
        string="Total amortization", digits=(16, AMOUNT_DIGITS), compute="_compute_total_amortization")

    @api.depends("instrument_id")
    def _compute_current_count(self):
        for schedule in self:
            schedule.current_count = len(schedule.instrument_id.payment_ids)

    @api.depends("line_ids.amortization_amount")
    def _compute_total_amortization(self):
        for schedule in self:
            schedule.total_amortization = sum(schedule.line_ids.mapped("amortization_amount"))

    @api.constrains("payment_count", "installment_count", "nominal_rate")
    def _check_values(self):
        for schedule in self:
            if not 1 <= schedule.payment_count <= MAX_PAYMENTS:
                raise ValidationError(_("The number of payments must be between 1 and %(limit)s.", limit=MAX_PAYMENTS))
            if schedule.nominal_rate < 0:
                raise ValidationError(_("The rate cannot be negative."))

    # ------------------------------------------------------------------
    # Calculation
    # ------------------------------------------------------------------
    def _get_year_fraction(self, start, end):
        """Part of the year between two payments. With 30/360, a whole period
        has the same income whatever its months are."""
        day_base = self.instrument_id.day_base
        months = 12 * (end.year - start.year) + end.month - start.month
        same_day = (start.day == end.day or _is_month_end(start) and end.day >= start.day
                    or _is_month_end(end) and start.day >= end.day)
        if day_base == "30_360" and months == int(self.frequency) and same_day:
            return months / 12
        days = self.instrument_id._count_days(start, end, day_base)
        return days / (365 if day_base == "act_365" else 360)

    def _get_incomes(self, rows):
        """Income of each row, from its rate and the capital before it.

        :param rows: list of (date, rate, amortization), in order
        """
        months = relativedelta(months=int(self.frequency))
        previous, residual, incomes = None, 100.0, []
        for day, rate, amortization in rows:
            start = previous or self.instrument_id.issue_date or day - months
            if start >= day:
                raise UserError(_("The payments must be after the issue date."))
            incomes.append(float_round(
                residual * rate / 100 * self._get_year_fraction(start, day), precision_digits=AMOUNT_DIGITS))
            previous, residual = day, residual - amortization
        return incomes

    def _get_amortizations(self):
        """The last installment takes the rounding, so they add up to 100."""
        count = self.installment_count if self.amortization_type == "installments" else 1
        if not 1 <= count <= self.payment_count:
            raise UserError(_("The number of installments must be between 1 and the number of payments."))
        installment = float_round(100 / count, precision_digits=AMOUNT_DIGITS)
        last = float_round(100 - installment * (count - 1), precision_digits=AMOUNT_DIGITS)
        return [0.0] * (self.payment_count - count) + [installment] * (count - 1) + [last]

    def _reopen(self):
        return {
            "type": "ir.actions.act_window", "name": _("Generate the schedule"), "res_model": self._name,
            "res_id": self.id, "view_mode": "form", "target": "new", "context": {"dialog_size": "extra-large"},
        }

    # ------------------------------------------------------------------
    # Buttons
    # ------------------------------------------------------------------
    def action_generate(self):
        self.ensure_one()
        self.instrument_id._check_schedule_access()
        # From the first date, not from the previous one: the 31st would be lost after February.
        dates = [self.first_date + relativedelta(months=int(self.frequency) * index) for index in range(self.payment_count)]
        rows = [(day, self.nominal_rate, amortization) for day, amortization in zip(dates, self._get_amortizations())]
        # The dates of the index entered by hand are kept.
        index_dates = {payment.payment_date: payment.index_date for payment in self.instrument_id.payment_ids}
        self.line_ids = [Command.clear(), *(Command.create({
            "payment_date": day, "index_date": index_dates.get(day), "nominal_rate": rate, "income_amount": income, "amortization_amount": amortization,
        }) for (day, rate, amortization), income in zip(rows, self._get_incomes(rows)))]
        return self._reopen()

    def action_recalculate(self):
        """Income again, from the rates and the amortizations of the rows."""
        self.ensure_one()
        self.instrument_id._check_schedule_access()
        lines = self.line_ids.sorted("payment_date")
        incomes = self._get_incomes([(line.payment_date, line.nominal_rate, line.amortization_amount) for line in lines])
        for line, income in zip(lines, incomes):
            line.income_amount = income
        return self._reopen()

    def action_save(self):
        self.ensure_one()
        self.instrument_id._replace_schedule([{
            "payment_date": line.payment_date, "record_date": line.record_date, "nominal_rate": line.nominal_rate,
            "income_amount": line.income_amount, "amortization_amount": line.amortization_amount,
            "index_date": line.index_date,
        } for line in self.line_ids])
        return {"type": "ir.actions.act_window_close"}


class InvestmentBondScheduleLine(models.TransientModel):
    _name = "investment.bond.schedule.line"
    _description = "Investment bond schedule generator line"
    _order = "payment_date, id"

    schedule_id = fields.Many2one("investment.bond.schedule", required=True, index=True, ondelete="cascade")
    payment_date = fields.Date(string="Payment date", required=True)
    record_date = fields.Date(string="Record date")
    nominal_rate = fields.Float(string="Annual rate (%)", digits=(16, 6))
    income_amount = fields.Float(string="Income", digits=(16, AMOUNT_DIGITS))
    amortization_amount = fields.Float(string="Amortization", digits=(16, AMOUNT_DIGITS))
    index_date = fields.Date(string="Index date")
