from odoo import models


class AccountMove(models.Model):
    _inherit = "account.move"

    def _post(self, soft=True):
        posted = super()._post(soft)
        # sudo: whoever posts may have no access to the term deposits.
        for operation in posted.sudo().investment_operation_id:
            if operation._get_current_moves() & posted:
                operation._get_renewal()._reconcile_renewal()
        return posted
