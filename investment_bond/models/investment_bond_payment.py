from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import float_compare, format_date

# Digits of the amounts for each 100 nominals.
AMOUNT_DIGITS = 6
LOGGED_FIELDS = ("payment_date", "record_date", "nominal_rate", "income_amount", "amortization_amount")


class InvestmentBondPayment(models.Model):
    """One payment of the schedule of a bond, for each 100 original nominals."""

    _name = "investment.bond.payment"
    _description = "Investment bond payment"
    _inherit = ["investment.record.mixin"]
    _fixed_field = "instrument_id"
    _order = "instrument_id, payment_date, id"
    _rec_name = "payment_date"

    instrument_id = fields.Many2one(
        "investment.instrument", string="Bond", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one(related="instrument_id.company_id", store=True, index=True)
    payment_date = fields.Date(string="Payment date", required=True)
    record_date = fields.Date(
        string="Record date",
        help="Who holds the bond at the end of this day receives the payment. If empty, the day before the payment.",
    )
    nominal_rate = fields.Float(string="Annual rate (%)", digits=(16, 6), help="Only informative.")
    income_amount = fields.Float(
        string="Income", digits=(16, AMOUNT_DIGITS), help="Interest paid for each 100 original nominals.")
    amortization_amount = fields.Float(
        string="Amortization", digits=(16, AMOUNT_DIGITS), help="Capital paid back for each 100 original nominals.")
    residual_after = fields.Float(
        string="Residual value after", digits=(16, AMOUNT_DIGITS), compute="_compute_residual_after",
        help="Capital still to be paid back after this payment, for each 100 original nominals.",
    )

    _date_uniq = models.Constraint(
        "UNIQUE (instrument_id, payment_date)", "The bond already has a payment on that date.")
    _amounts_positive = models.Constraint(
        "CHECK (income_amount >= 0 AND amortization_amount >= 0 AND nominal_rate >= 0 "
        "AND COALESCE(income_amount, 0) + COALESCE(amortization_amount, 0) > 0)",
        "Each payment needs an income or an amortization, and none can be negative.",
    )
    _record_date_before = models.Constraint(
        "CHECK (record_date <= payment_date)", "The record date cannot be after the payment.")

    @api.depends("payment_date", "amortization_amount", "instrument_id.payment_ids.payment_date",
                 "instrument_id.payment_ids.amortization_amount")
    def _compute_residual_after(self):
        for payment in self:
            before = payment.instrument_id.payment_ids.filtered(
                lambda item, day=payment.payment_date: item.payment_date and day and item.payment_date <= day)
            payment.residual_after = 100 - sum(before.mapped("amortization_amount"))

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
        payments._log(_("Payments added to the schedule"))
        return payments

    def write(self, vals):
        names = [name for name in LOGGED_FIELDS if name in vals]
        old = {payment: ([payment[name] for name in names], payment._describe()) for payment in self}
        result = super().write(vals)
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
        self._log(_("Payments removed from the schedule"))
        return super().unlink()
