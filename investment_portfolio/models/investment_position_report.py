from datetime import datetime

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL, format_date

from .investment_cost_pool import QUANTITY_PRECISION
from .res_company import COST_METHODS, COST_SCOPES

DATE_KEY = "investment_position_date"


class InvestmentPositionReport(models.Model):
    """Holdings by account and instrument, today or at a past date.

    Calculated from the ledger on each query, so it is never out of date.
    With unified cost, each account shows its quantity at the average cost of
    the company; one line takes the cents left, so the total is exact.
    """

    _name = "investment.position.report"
    _description = "Investment position"
    _auto = False
    _order = "partner_id, account_id, instrument_id, id"
    _rec_name = "instrument_id"
    _depends = {
        "investment.ledger": [
            "date", "operation_id", "pool_id", "company_id", "account_id", "instrument_id", "quantity", "cost",
            "currency_id", "amount_currency", "reversal_of_id",
        ],
        "investment.cost.pool": ["cost_method", "cost_scope"],
        "investment.account": ["partner_id"],
        "investment.instrument": ["type_id", "currency_id"],
        "res.company": ["currency_id"],
        "res.currency": ["decimal_places"],
    }

    position_date = fields.Date(string="Position date", readonly=True)
    company_id = fields.Many2one("res.company", readonly=True)
    company_currency_id = fields.Many2one("res.currency", string="Company currency", readonly=True)
    partner_id = fields.Many2one("res.partner", string="Institution", readonly=True)
    account_id = fields.Many2one("investment.account", string="Account", readonly=True)
    instrument_id = fields.Many2one("investment.instrument", string="Instrument", readonly=True)
    type_id = fields.Many2one("investment.instrument.type", string="Instrument type", readonly=True)
    instrument_currency_id = fields.Many2one("res.currency", string="Main currency", readonly=True)
    pool_id = fields.Many2one("investment.cost.pool", string="Pool", readonly=True)
    cost_method = fields.Selection(COST_METHODS, string="Cost method", readonly=True)
    cost_scope = fields.Selection(COST_SCOPES, string="Cost scope", readonly=True)
    quantity = fields.Float(digits=QUANTITY_PRECISION, readonly=True)
    unit_cost = fields.Float(string="Unit cost", digits="Investment price", readonly=True, aggregator="sum")
    cost = fields.Monetary(string="Total cost", currency_field="company_currency_id", readonly=True)
    portfolio_percent = fields.Float(
        string="% of portfolio", digits=(16, 2), readonly=True, aggregator="sum",
        help="Over the total cost of the company at that date, whatever the filters are.",
    )
    currency_id = fields.Many2one(
        "res.currency", string="Original currency", readonly=True, help="Empty if the cost mixes several currencies.",
    )
    amount_currency = fields.Monetary(string="Cost in original currency", readonly=True)

    @api.model
    def _get_position_date(self):
        value = self.env.context.get(DATE_KEY)
        if not value:
            return fields.Date.context_today(self)
        try:
            # It comes from the browser: only the format of the wizard is valid.
            return datetime.strptime(value, "%Y-%m-%d").date()
        except (TypeError, ValueError) as error:
            raise UserError(_("The date of the position is not valid.")) from error

    @property
    def _table_query(self) -> SQL:
        return SQL("""
            WITH movement AS (
                -- A cancellation has the date of its operation: neither counts, at any date.
                SELECT line.*
                  FROM investment_ledger line
                 WHERE line.date <= %(date)s
                   AND line.reversal_of_id IS NULL
                   AND NOT EXISTS (SELECT 1 FROM investment_ledger reversal WHERE reversal.reversal_of_id = line.id)
            ), step AS (
                -- Transfers inside a unified pool do not change it.
                SELECT pool_id, operation_id, MIN(id) AS id, SUM(quantity) AS quantity
                  FROM movement
              GROUP BY pool_id, operation_id
                HAVING SUM(quantity) != 0
            ), balance AS (
                SELECT pool_id, id, SUM(quantity) OVER (PARTITION BY pool_id ORDER BY id) AS quantity
                  FROM step
            ), sold_out AS (
                -- The original currency starts again when the holding is sold out.
                SELECT pool_id, COALESCE(MAX(id) FILTER (WHERE quantity = 0), 0) AS id
                  FROM balance
              GROUP BY pool_id
            ), origin AS (
                SELECT movement.pool_id, MIN(movement.currency_id) AS currency_id,
                       SUM(movement.amount_currency) AS amount_currency
                  FROM movement
                  JOIN step ON step.pool_id = movement.pool_id AND step.operation_id = movement.operation_id
                  JOIN sold_out ON sold_out.pool_id = movement.pool_id
                 WHERE step.id > sold_out.id
              GROUP BY movement.pool_id
                HAVING COUNT(*) = COUNT(movement.currency_id)
                   AND MIN(movement.currency_id) = MAX(movement.currency_id)
            ), pool AS (
                SELECT pool_id, SUM(quantity) AS quantity, SUM(cost) AS cost
                  FROM movement
              GROUP BY pool_id
            ), holding AS (
                SELECT MIN(id) AS id, company_id, account_id, instrument_id, pool_id, SUM(quantity) AS quantity
                  FROM movement
              GROUP BY company_id, account_id, instrument_id, pool_id
                HAVING SUM(quantity) != 0
            ), share AS (
                SELECT holding.*,
                       company.currency_id AS company_currency_id,
                       origin.currency_id,
                       pool.cost AS pool_cost,
                       origin.amount_currency AS pool_amount,
                       ROUND(pool.cost * holding.quantity / pool.quantity, company_currency.decimal_places) AS cost,
                       ROUND(origin.amount_currency * holding.quantity / pool.quantity, currency.decimal_places) AS amount,
                       ROW_NUMBER() OVER (PARTITION BY holding.pool_id ORDER BY holding.id DESC) AS position
                  FROM holding
                  JOIN pool ON pool.pool_id = holding.pool_id
                  JOIN res_company company ON company.id = holding.company_id
                  JOIN res_currency company_currency ON company_currency.id = company.currency_id
             LEFT JOIN origin ON origin.pool_id = holding.pool_id
             LEFT JOIN res_currency currency ON currency.id = origin.currency_id
            ), line AS (
                SELECT share.*,
                       cost + CASE WHEN position = 1 THEN pool_cost - SUM(cost) OVER same_pool ELSE 0 END AS line_cost,
                       amount + CASE WHEN position = 1 THEN pool_amount - SUM(amount) OVER same_pool ELSE 0 END
                           AS line_amount
                  FROM share
                WINDOW same_pool AS (PARTITION BY pool_id)
            )
            SELECT line.id,
                   %(date)s::date AS position_date,
                   line.company_id,
                   line.company_currency_id,
                   account.partner_id,
                   line.account_id,
                   line.instrument_id,
                   instrument.type_id,
                   instrument.currency_id AS instrument_currency_id,
                   line.pool_id,
                   cost_pool.cost_method,
                   cost_pool.cost_scope,
                   line.quantity,
                   line.line_cost AS cost,
                   line.line_cost / line.quantity AS unit_cost,
                   100 * line.line_cost / NULLIF(SUM(line.line_cost) OVER (PARTITION BY line.company_id), 0)
                       AS portfolio_percent,
                   line.currency_id,
                   line.line_amount AS amount_currency
              FROM line
              JOIN investment_account account ON account.id = line.account_id
              JOIN investment_instrument instrument ON instrument.id = line.instrument_id
              JOIN investment_cost_pool cost_pool ON cost_pool.id = line.pool_id
        """, date=self._get_position_date())

    def _read_group_select(self, aggregate_spec, query):
        """Totals that only make sense for one instrument or one company.

        Adding units of different instruments means nothing: left empty.
        """
        single = {"quantity:sum": "instrument_id", "unit_cost:sum": "instrument_id", "portfolio_percent:sum": "company_id"}
        if aggregate_spec not in single:
            return super()._read_group_select(aggregate_spec, query)
        # The check of the field access is in super.
        total = super()._read_group_select(aggregate_spec, query)
        if aggregate_spec == "unit_cost:sum":
            total = SQL(
                "SUM(%s) / NULLIF(SUM(%s), 0)",
                self._field_to_sql(self._table, "cost", query), self._field_to_sql(self._table, "quantity", query),
            )
        same = [self._field_to_sql(self._table, single[aggregate_spec], query)]
        if aggregate_spec == "unit_cost:sum":
            same.append(self._field_to_sql(self._table, "company_currency_id", query))
        condition = SQL(" AND ").join(SQL("MIN(%s) = MAX(%s)", field, field) for field in same)
        return SQL("CASE WHEN %s THEN %s END", condition, total)

    def action_open_operations(self):
        """Operations behind the holding, up to the date of the position."""
        self.ensure_one()
        self.check_access("read")
        return {
            "type": "ir.actions.act_window",
            "name": _("Operations of %(instrument)s", instrument=self.instrument_id.display_name),
            "res_model": "investment.operation",
            "view_mode": "list,form",
            "domain": [
                ("instrument_id", "=", self.instrument_id.id), ("state", "in", ("confirmed", "settled")),
                ("trade_date", "<=", self._get_position_date()),
                "|", ("account_id", "=", self.account_id.id), ("dest_account_id", "=", self.account_id.id),
            ],
            "context": {"create": False},
        }


class InvestmentPositionDate(models.TransientModel):
    _name = "investment.position.date"
    _description = "Investment position at a date"

    date = fields.Date(required=True, default=fields.Date.context_today)

    def action_open_position(self):
        self.ensure_one()
        self.check_access("read")
        if self.date > fields.Date.context_today(self):
            raise UserError(_("Choose today or a past date."))
        action = self.env["ir.actions.actions"]._for_xml_id("investment_portfolio.action_investment_position")
        action["display_name"] = _("Position at %(date)s", date=format_date(self.env, self.date))
        action["name"] = action["display_name"]
        action["context"] = {DATE_KEY: fields.Date.to_string(self.date)}
        return action
