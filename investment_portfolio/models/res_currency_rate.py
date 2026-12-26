from odoo import api, models


class ResCurrencyRate(models.Model):
    """The official rate also completes the operations that wait for the close."""

    _inherit = "res.currency.rate"

    def _get_waiting_operations(self):
        return self.env["investment.operation"]._get_waiting_for([
            ("is_rate_pending", "=", True), ("currency_id", "in", self.currency_id.ids),
            ("trade_date", "in", list(set(self.mapped("name")))),
        ]) if self else self.env["investment.operation"]

    @api.model_create_multi
    def create(self, vals_list):
        rates = super().create(vals_list)
        rates._get_waiting_operations()._take_close_values()
        return rates

    def write(self, vals):
        operations = self._get_waiting_operations()
        result = super().write(vals)
        (operations | self._get_waiting_operations())._take_close_values()
        return result

    def unlink(self):
        operations = self._get_waiting_operations()
        result = super().unlink()
        operations._take_close_values()
        return result
