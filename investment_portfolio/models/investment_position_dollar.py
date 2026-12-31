from odoo import api, models

from ..dollar_replay import DollarReplay


class InvestmentPositionReport(models.Model):
    """Cost in dollars, with every purchase at the rate of its own date."""

    _inherit = "investment.position.report"

    @api.model
    def _get_dollar_costs(self, company, instruments, day, display, is_paid=False):
        """:return: dict {pool id: cost}, empty if it is unknown"""
        return self._replay_dollars(company, instruments, day, display, is_paid)[0]

    @api.model
    def _replay_dollars(self, company, instruments, day, display, is_paid=False):
        """The operations are followed one by one, so the result for a date does
        not depend on what came later, changes of the cost rule included.

        :param is_paid: the purchases in dollars count for what was paid,
            instead of converting their cost with the rate of ``display``
        :return: tuple of dicts {pool id: cost} and {sale: cost of what it
            took}, empty if the rate of a purchase inside is missing
        """
        # sudo: called with the holdings already allowed to the user.
        lines = self.env["investment.ledger"].sudo().search([
            ("company_id", "=", company.id), ("instrument_id", "in", instruments.ids), ("date", "<=", day),
            ("reversal_of_id", "=", False), ("reversal_ids", "=", False), ("operation_id", "!=", False),
        ], order="id")
        Rate = self.env["investment.fx.rate"]
        purchases = lines.operation_id.filtered(lambda op: op.operation_type in ("buy", "opening"))
        rates = Rate._get_rates(
            company, display, [operation.acquisition_date or operation.trade_date for operation in purchases])
        dollar = Rate._get_dollar()
        replay = DollarReplay(company.currency_id, self._get_first_methods(company, instruments))
        for operation, op_lines in lines.grouped("operation_id").items():
            kind = operation.operation_type
            if kind in ("buy", "opening"):
                is_own = is_paid and operation.currency_id == dollar
                replay.acquire(
                    operation, op_lines, rates.get(operation.acquisition_date or operation.trade_date),
                    paid=sum(op_lines.mapped("amount_currency")) if is_own else None)
            elif kind == "payment":
                replay.amortize(operation, op_lines)
            elif kind != "split" and (kind != "transfer" or len(op_lines.pool_id) > 1):
                # A split and a transfer with unified cost do not change it.
                replay.move(operation, op_lines)
        return {pool.id: replay.get_cost(pool) for pool in lines.pool_id}, replay.sold

    @api.model
    def _get_first_methods(self, company, instruments):
        """Cost method of each instrument with its first operation."""
        # sudo: called with the holdings already allowed to the user.
        pools = self.env["investment.cost.pool"].sudo().search([
            ("company_id", "=", company.id), ("instrument_id", "in", instruments.ids),
            # The unused ones may keep the rule of a cancelled change.
            ("last_operation_id", "!=", False)])
        methods = {pool.instrument_id: pool.cost_method for pool in pools}
        # sudo: as above.
        changes = self.env["investment.operation"].sudo().search([
            ("company_id", "=", company.id), ("instrument_id", "in", instruments.ids),
            ("operation_type", "=", "cost_change"), ("state", "=", "confirmed"),
        ], order="trade_date desc, id desc")
        methods.update({change.instrument_id: change.old_cost_method for change in changes})
        return methods
