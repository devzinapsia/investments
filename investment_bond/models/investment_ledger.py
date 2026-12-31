from odoo import api, models


class InvestmentLedger(models.Model):
    _inherit = "investment.ledger"

    @api.model_create_multi
    def create(self, vals_list):
        """Each movement of a bond at amortized cost keeps the index of its
        date: the next accrual starts from it, whatever is corrected later."""
        Pool, Operation = self.env["investment.cost.pool"], self.env["investment.operation"]
        for vals in vals_list:
            pool = Pool.browse(vals.get("pool_id"))
            if vals.get("reversal_of_id") or not pool.instrument_id.adjustment_index or not pool._is_amortized_cost():
                continue
            is_payment = Operation.browse(vals.get("operation_id")).operation_type == "payment"
            vals["index_value"] = pool._get_index_value(vals["date"], is_payment)
        return super().create(vals_list)
