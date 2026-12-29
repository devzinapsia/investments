from odoo import _, models
from odoo.exceptions import UserError


class AccountPaymentRegister(models.TransientModel):
    _inherit = "account.payment.register"

    def _create_payments(self):
        self._check_term_deposit_journal()
        return super()._create_payments()

    def _check_term_deposit_journal(self):
        """A deposit is paid and collected with a journal of its currency."""
        self.ensure_one()
        currency = self.journal_id.currency_id or self.journal_id.company_id.currency_id
        # sudo: whoever pays may have no access to the investments.
        operations = self.line_ids.move_id.sudo().investment_operation_id
        operations._check_renewal_pending()
        instruments = operations.instrument_id
        for deposit in instruments._get_term_deposits().values():
            if deposit.currency_id != currency:
                raise UserError(_(
                    "%(deposit)s is in %(currency)s: choose a bank journal in that currency.",
                    deposit=deposit.display_name, currency=deposit.currency_id.name,
                ))
