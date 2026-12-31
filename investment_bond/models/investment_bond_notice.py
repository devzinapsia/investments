import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import format_date

_logger = logging.getLogger(__name__)

ACTIVITY_TYPE = "investment_bond.mail_activity_type_payment"


class InvestmentBondNotice(models.Model):
    """Which payments each company was already notified of. The bond can be
    shared by several ones, so it is not a field of the payment."""

    _name = "investment.bond.notice"
    _description = "Investment bond payment notice"

    payment_id = fields.Many2one("investment.bond.payment", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one("res.company", required=True, index=True, ondelete="cascade")
    activity_id = fields.Many2one("mail.activity", ondelete="set null")

    _payment_uniq = models.Constraint("UNIQUE (payment_id, company_id)", "The payment was already notified.")

    @api.model
    def _cron_notify_payments(self):
        """One activity for each payment close to its date or not registered.
        Running it again changes nothing."""
        # sudo: for every company. It is not public: only the scheduled action
        # calls it, and only the chosen user of each company is notified.
        self = self.sudo()
        for company in self.env["res.company"].search([("investment_bond_notice_user_id", "!=", False)]):
            company_self = self.with_company(company)
            limit = fields.Date.context_today(self) + timedelta(days=company.investment_bond_notice_days)
            due = company_self.env["investment.instrument"]._get_portfolio_bonds(company)._get_pending_payments(company, limit)
            notices = company_self.search([("company_id", "=", company.id)])
            # Sold or already registered: the activity has no use any more.
            old = notices.filtered(lambda item, due=due: item.payment_id not in due)
            notices -= old
            old._drop()
            for payment in due - notices.payment_id:
                company_self._notify(payment, company)

    def _notify(self, payment, company):
        user = company.investment_bond_notice_user_id
        if not user.active or company not in user.company_ids:
            return
        bond = payment.instrument_id
        try:
            with self.env.cr.savepoint():
                translated = self.with_context(lang=user.lang)
                activity = bond.with_context(lang=user.lang).activity_schedule(
                    ACTIVITY_TYPE, date_deadline=payment.payment_date, user_id=user.id,
                    summary=translated.env._(
                        "Payment of %(bond)s of %(date)s (%(company)s)", bond=bond.display_name,
                        date=format_date(translated.env, payment.payment_date), company=company.name))
                self.create({"payment_id": payment.id, "company_id": company.id, "activity_id": activity.id})
        except (UserError, AccessError):
            # One user without access must not stop the other companies.
            _logger.warning("Investment bond payment %s: it could not be notified", payment.id)

    def _drop(self):
        self.activity_id.unlink()
        self.unlink()
