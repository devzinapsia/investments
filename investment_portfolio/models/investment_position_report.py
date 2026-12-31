from collections import defaultdict
from datetime import datetime

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL, format_date

from ..fields import Quantity
from .investment_cost_pool import QUANTITY_PRECISION
from .investment_fx_rate import RATE_TYPES
from .investment_quote_mixin import QUOTE_SOURCES
from .res_company import COST_METHODS, COST_SCOPES

DATE_KEY = "investment_position_date"
CURRENCY_KEY = "investment_position_currency"
DISPLAY_CURRENCIES = [("company", "Local currency"), ("official", "Official dollar"), *RATE_TYPES,
                      ("instrument", "Dollar of each instrument")]
# Totals left empty when a line does not have the value.
OPTIONAL_AMOUNTS = ("market_value", "cost_display", "gain")
# See _get_fixed_income_values.
FIXED_INCOME_FIELDS = {
    "maturity_date": "date", "accrued_interest": "numeric", "index_adjustment": "numeric", "residual_value": "numeric",
    "parity": "numeric",
}


class InvestmentPositionReport(models.Model):
    """Holdings by account and instrument, today or at a past date.

    Calculated from the ledger on each query, so it is never out of date.
    With unified cost, each account shows its quantity at the average cost of
    the company; one line takes the cents left, so the total is exact.

    The market value and the cost in dollars are empty, never zero, when a
    price or a rate is missing. As Odoo reads an empty number as zero, the
    has_* fields tell them apart.
    """

    _name = "investment.position.report"
    _description = "Investment position"
    _auto = False
    _order = "partner_id, account_id, instrument_id, id"
    _rec_name = "instrument_id"
    _depends = {
        "investment.ledger": [
            "date", "operation_id", "pool_id", "company_id", "account_id", "instrument_id", "quantity", "cost",
            "currency_id", "amount_currency", "adjustment", "reversal_of_id",
        ],
        "investment.cost.pool": ["cost_method", "cost_scope", "dollar"],
        "investment.operation": [
            "company_id", "instrument_id", "operation_type", "state", "trade_date", "old_cost_method", "old_cost_scope",
            "old_dollar"],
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
    quantity = Quantity(digits=QUANTITY_PRECISION, readonly=True)
    unit_cost = fields.Float(string="Unit cost", digits="Investment price", readonly=True, aggregator="sum")
    display_currency_id = fields.Many2one("res.currency", string="Shown in", readonly=True)
    cost_display = fields.Monetary(string="Total cost", currency_field="display_currency_id", readonly=True)
    has_cost = fields.Boolean(string="Has cost", readonly=True)
    price_id = fields.Many2one("investment.price", string="Price used", readonly=True)
    price = fields.Float(digits="Investment price", readonly=True, aggregator=None)
    price_currency_id = fields.Many2one("res.currency", string="Price currency", readonly=True)
    price_date = fields.Date(string="Price date", readonly=True)
    price_source = fields.Selection(QUOTE_SOURCES, string="Price source", readonly=True)
    market_value = fields.Monetary(string="Market value", currency_field="display_currency_id", readonly=True)
    has_market_value = fields.Boolean(string="Has market value", readonly=True)
    gain = fields.Monetary(
        currency_field="display_currency_id", readonly=True, help="Market value minus the original cost.")
    has_gain = fields.Boolean(string="Has gain", readonly=True)
    return_percent = fields.Float(string="% return", digits=(16, 2), readonly=True, aggregator="sum")
    has_portfolio_percent = fields.Boolean(string="Has % of portfolio", readonly=True)
    cost = fields.Monetary(string="Cost in company currency", currency_field="company_currency_id", readonly=True)
    book_value = fields.Monetary(
        string="Book value", currency_field="company_currency_id", readonly=True,
        help="Cost plus the holding results booked by the valuations, in company currency.",
    )
    portfolio_percent = fields.Float(
        string="% of portfolio", digits=(16, 2), readonly=True, aggregator="sum",
        help="Over the market value of the company at that date, whatever the filters are. Empty if any price is missing.",
    )
    currency_id = fields.Many2one(
        "res.currency", string="Original currency", readonly=True, help="Empty if the cost mixes several currencies.",
    )
    amount_currency = fields.Monetary(string="Cost in original currency", readonly=True)
    maturity_date = fields.Date(string="Maturity", readonly=True)
    accrued_interest = fields.Monetary(
        string="Accrued interest", currency_field="instrument_currency_id", readonly=True, aggregator=None,
        help="Interest of the fixed income up to the date of the position, in its currency.",
    )
    index_adjustment = fields.Monetary(
        string="Index adjustment", currency_field="instrument_currency_id", readonly=True, aggregator=None,
        help="Change of the capital by its index up to the date of the position.",
    )
    residual_value = fields.Float(
        string="Residual value", digits=(16, 4), readonly=True, aggregator=None,
        help="Capital not paid back yet, for each 100 original nominals.",
    )
    parity = fields.Float(
        string="% parity", digits=(16, 2), readonly=True, aggregator=None,
        help="Price over the technical value: the residual value plus the accrued interest. A price in other currency "
             "is converted with the dollar of the instrument.",
    )
    has_accrued_interest = fields.Boolean(string="Has accrued interest", readonly=True)
    has_index_adjustment = fields.Boolean(string="Has index adjustment", readonly=True)
    has_residual_value = fields.Boolean(string="Has residual value", readonly=True)
    has_parity = fields.Boolean(string="Has parity", readonly=True)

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

    @api.model
    def _get_display_currency(self):
        value = self.env.context.get(CURRENCY_KEY) or "company"
        if value not in dict(DISPLAY_CURRENCIES):
            raise UserError(_("The currency of the position is not valid."))
        return value

    # ------------------------------------------------------------------
    # Prices, rates and cost in dollars
    # ------------------------------------------------------------------
    @api.model
    def _get_price_rate(self, price, company, day):
        """Company currency per unit of the currency of the price."""
        return self._get_instrument_rate(price.instrument_id, price.currency_id, company, day)

    @api.model
    def _get_instrument_rate(self, instrument, currency, company, day):
        """Company currency per unit of ``currency``. Dollars use the one of
        the instrument; the rest, the official rate."""
        Rate, dollar = self.env["investment.fx.rate"], "official"
        if currency == Rate._get_dollar() != company.currency_id:
            dollar = instrument._get_dollar_type(company, day)
        return Rate._get_rates(company, dollar, [day], currency).get(day)

    @api.model
    def _get_parity(self, instrument, price, technical_value, company, day):
        """Price over the technical value, both for the price base.

        :param technical_value: in the main currency of the instrument
        :return: percentage, or None if anything is missing
        """
        if not price or not technical_value:
            return None
        amount = price.price
        if price.currency_id != instrument.currency_id:
            price_rate = self._get_price_rate(price, company, day)
            main_rate = self._get_instrument_rate(instrument, instrument.currency_id, company, day)
            if not price_rate or not main_rate:
                return None
            amount *= price_rate / main_rate
        return 100 * amount / technical_value

    @api.model
    def _get_position_data(self, day, display, companies=None):
        """What the query cannot calculate by itself.

        :param companies: only these ones, all by default
        :return: dict with ``values``, one per company and instrument, and
            ``costs``, the cost in dollars of each pool, empty if unknown
        """
        # sudo: the record rules apply to the lines of the report.
        Ledger = self.env["investment.ledger"].sudo()
        Rate = self.env["investment.fx.rate"]
        domain = [("date", "<=", day)]
        if companies is not None:
            domain.append(("company_id", "in", companies.ids))
        held = defaultdict(self.env["investment.instrument"].sudo().browse)
        for company, instrument, quantity in Ledger._read_group(
                domain, ["company_id", "instrument_id"], ["quantity:sum"]):
            if quantity:
                held[company] |= instrument
        data = {"values": [], "costs": {}}
        for company, instruments in held.items():
            prices = self.env["investment.price"]._get_prices(company, instruments, day)
            # {dollar: instruments shown in it}; one for all, unless each uses its own.
            groups = {display: instruments}
            if display == "instrument":
                groups = instruments.grouped(lambda item, company=company: item._get_dollar_type(company, day))
            display_rates = {}
            for dollar, group in groups.items():
                rate = 1.0 if dollar == "company" else Rate._get_rates(company, dollar, [day]).get(day)
                display_rates.update(dict.fromkeys(group, rate))
            price_rates = {}
            fixed_income = self.with_company(company)._get_fixed_income_values(instruments, day)
            for instrument in instruments:
                price = prices.get(instrument)
                key = price and (price.currency_id, instrument._get_dollar_type(company, day))
                if price and key not in price_rates:
                    price_rates[key] = self._get_price_rate(price, company, day)
                values = fixed_income.get(instrument, {})
                values["parity"] = self._get_parity(instrument, price, values.pop("technical_value", None), company, day)
                data["values"].append({
                    "company": company, "instrument": instrument, "price": price,
                    "price_rate": price and price_rates[key], "display_rate": display_rates[instrument],
                    **dict.fromkeys(FIXED_INCOME_FIELDS), **values,
                })
            if display != "company":
                for dollar, group in groups.items():
                    data["costs"].update(self._get_dollar_costs(company, group, day, dollar, display == "instrument"))
        return data

    @api.model
    def _get_fixed_income_values(self, instruments, day):
        """Extension point, for the company of the environment: maturity and, per unit, accrued interest and index
        adjustment. Also the residual value and the technical value for the
        price base; the last one gives the parity. What is unknown is left out.

        :return: dict {instrument: dict with the names of the fields}
        """
        return {}

    @api.model
    def _get_dollar_costs(self, company, instruments, day, display, is_paid=False):
        """:return: dict {pool id: cost}, empty if it is unknown"""
        return self._replay_dollars(company, instruments, day, display, is_paid)[0]

    @api.model
    def _replay_dollars(self, company, instruments, day, display, is_paid=False):
        """Cost of each pool with every purchase at the rate of its own date.

        The operations are followed one by one, so the result for a date does
        not depend on what came later, changes of the cost rule included.

        :param is_paid: the purchases in dollars count for what was paid,
            instead of converting their cost with the rate of ``display``
        :return: tuple of dicts {pool id: cost} and {sale: cost of what it
            took}, empty if the rate of a purchase inside is missing
        """
        lines = self.env["investment.ledger"].sudo().search([
            ("company_id", "=", company.id), ("instrument_id", "in", instruments.ids), ("date", "<=", day),
            ("reversal_of_id", "=", False), ("reversal_ids", "=", False), ("operation_id", "!=", False),
        ], order="id")
        purchases = lines.operation_id.filtered(lambda op: op.operation_type in ("buy", "opening"))
        rates = self.env["investment.fx.rate"]._get_rates(
            company, display, [operation.acquisition_date or operation.trade_date for operation in purchases])
        methods = self._get_first_methods(company, instruments)
        # {pool id: {lot id, or None with the average: [cost, cost in dollars]}}
        state = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
        is_zero = company.currency_id.is_zero
        sold, dollar = {}, self.env["investment.fx.rate"]._get_dollar()

        def _take(pool_id, key, cost):
            """Dollars of a part of the cost."""
            entry = state[pool_id][key]
            dollars = entry[1]
            if is_zero(entry[0] - cost):
                # Sold out: an unknown cost does not reach the next purchase.
                state[pool_id].pop(key)
            elif dollars is not None:
                dollars *= cost / entry[0]
                entry[1] -= dollars
            entry[0] -= cost
            return dollars

        def _put(pool_id, key, cost, dollars):
            entry = state[pool_id][key]
            entry[0] += cost
            entry[1] = None if dollars is None or entry[1] is None else entry[1] + dollars

        for operation, op_lines in lines.grouped("operation_id").items():
            instrument, kind = operation.instrument_id, operation.operation_type
            is_fifo = methods[instrument] == "fifo"
            if kind in ("buy", "opening"):
                rate = rates.get(operation.acquisition_date or operation.trade_date)
                cost = sum(op_lines.mapped("cost"))
                dollars = cost / rate if rate else None
                if is_paid and operation.currency_id == dollar:
                    dollars = sum(op_lines.mapped("amount_currency"))
                _put(op_lines.pool_id.id, operation.lot_ids.id if is_fifo else None, cost, dollars)
                continue
            if kind == "split" or (kind == "transfer" and len(op_lines.pool_id) == 1):
                continue
            if kind == "payment":
                # Its part of the cost goes away; what is left keeps its dollars.
                parts = operation.consumption_ids.filtered(lambda item: not item.reversed) if is_fifo else op_lines
                for part in parts:
                    pool_id, key = (part.lot_id.pool_id.id, part.lot_id.id) if is_fifo else (part.pool_id.id, None)
                    cost = part.cost if is_fifo else -part.cost
                    if not is_zero(cost):
                        _take(pool_id, key, cost)
                continue
            moved = {}  # dollars taken from each lot
            consumptions = operation.consumption_ids.filtered(lambda item: not item.reversed)
            for pool, items in consumptions.grouped(lambda item: item.lot_id.pool_id).items():
                if is_fifo:
                    moved.update({item.lot_id: _take(pool.id, item.lot_id.id, item.cost) for item in items})
                    continue
                cost = -sum(op_lines.filtered(lambda line, pool=pool: line.pool_id == pool and line.quantity < 0).mapped("cost"))
                dollars, quantity = _take(pool.id, None, cost), sum(items.mapped("quantity"))
                moved.update({item.lot_id: dollars and dollars * item.quantity / quantity for item in items})
            if kind == "sell":
                sold[operation] = None if None in moved.values() else sum(moved.values())
            if kind == "cost_change":
                methods[instrument] = operation.new_cost_method
                is_fifo = operation.new_cost_method == "fifo"
            # Transfers and changes of the cost rule create lots from others.
            quantities = defaultdict(float)
            for lot in operation.lot_ids:
                quantities[lot.origin_lot_id] += lot.initial_quantity
            for pool, lots in operation.lot_ids.grouped("pool_id").items():
                cost = sum(op_lines.filtered(lambda line, pool=pool: line.pool_id == pool and line.quantity > 0).mapped("cost"))
                for lot in lots:
                    dollars = moved[lot.origin_lot_id]
                    _put(
                        pool.id, lot.id if is_fifo else None, lot.cost if is_fifo else cost / len(lots),
                        dollars and dollars * lot.initial_quantity / quantities[lot.origin_lot_id])
        return {
            pool.id: None if any(entry[1] is None for entry in state[pool.id].values())
            else sum(entry[1] for entry in state[pool.id].values())
            for pool in lines.pool_id
        }, sold

    @api.model
    def _get_first_methods(self, company, instruments):
        """Cost method of each instrument with its first operation."""
        pools = self.env["investment.cost.pool"].sudo().search([
            ("company_id", "=", company.id), ("instrument_id", "in", instruments.ids),
            # The unused ones may keep the rule of a cancelled change.
            ("last_operation_id", "!=", False)])
        methods = {pool.instrument_id: pool.cost_method for pool in pools}
        changes = self.env["investment.operation"].sudo().search([
            ("company_id", "=", company.id), ("instrument_id", "in", instruments.ids),
            ("operation_type", "=", "cost_change"), ("state", "=", "confirmed"),
        ], order="trade_date desc, id desc")
        methods.update({change.instrument_id: change.old_cost_method for change in changes})
        return methods

    @staticmethod
    def _values_table(rows, columns):
        """Rows of Python as a table of SQL. ``columns``: name -> type."""
        rows = rows or [[None] * len(columns)]
        return SQL(
            "(SELECT %s FROM (VALUES %s) AS raw (%s))",
            SQL(", ").join(SQL("%s::%s AS %s", SQL.identifier(name), SQL(kind), SQL.identifier(name))
                           for name, kind in columns.items()),
            SQL(", ").join(SQL("(%s)", SQL(", ").join(SQL("%s", value) for value in row)) for row in rows),
            SQL(", ").join(map(SQL.identifier, columns)),
        )

    @property
    def _table_query(self) -> SQL:
        day, display = self._get_position_date(), self._get_display_currency()
        data = {"values": [], "costs": {}}
        # While Odoo loads, it only asks if the model has a table.
        if self.env.registry.ready:
            data = self._get_position_data(day, display)
        values = self._values_table([
            [item["company"].id, item["instrument"].id, item["price"] and item["price"].id,
             item["price"] and item["price"].price, item["price_rate"], item["display_rate"],
             *(item[name] for name in FIXED_INCOME_FIELDS)]
            for item in data["values"]
        ], {"company_id": "int", "instrument_id": "int", "price_id": "int", "price": "numeric", "price_rate": "numeric",
            "display_rate": "numeric", **FIXED_INCOME_FIELDS})
        costs = self._values_table(list(data["costs"].items()), {"pool_id": "int", "cost": "numeric"})
        is_company = display == "company"
        return SQL("""
            WITH movement AS (
                -- A cancellation has the date of its operation: neither counts, at any date.
                SELECT line.*
                  FROM investment_ledger line
                 WHERE line.date <= %(date)s
                   AND line.reversal_of_id IS NULL
                   AND NOT EXISTS (SELECT 1 FROM investment_ledger reversal WHERE reversal.reversal_of_id = line.id)
            ), step AS (
                -- Transfers inside a unified pool do not change it. The
                -- amortizations change the cost without changing the units.
                SELECT pool_id, operation_id, MIN(id) AS id, SUM(quantity) AS quantity
                  FROM movement
              GROUP BY pool_id, operation_id
                HAVING SUM(quantity) != 0 OR SUM(amount_currency) != 0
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
                SELECT pool_id, SUM(quantity) AS quantity, SUM(cost) AS cost, SUM(COALESCE(adjustment, 0)) AS adjustment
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
                       pool.adjustment AS pool_adjustment,
                       ROUND(pool.adjustment * holding.quantity / pool.quantity, company_currency.decimal_places) AS adjustment,
                       origin.amount_currency AS pool_amount,
                       display_currency.id AS display_currency_id,
                       ROUND(%(display_cost)s, display_currency.decimal_places) AS pool_display,
                       ROUND(%(display_cost)s * holding.quantity / pool.quantity, display_currency.decimal_places) AS display,
                       value.price_id,
                       value.price,
                       value.maturity_date,
                       value.residual_value,
                       value.parity,
                       ROUND(holding.quantity * value.accrued_interest, main_currency.decimal_places) AS accrued_interest,
                       ROUND(holding.quantity * value.index_adjustment, main_currency.decimal_places) AS index_adjustment,
                       ROUND(
                           holding.quantity * value.price * value.price_rate / instrument.price_base / value.display_rate,
                           display_currency.decimal_places
                       ) AS market_value,
                       ROUND(pool.cost * holding.quantity / pool.quantity, company_currency.decimal_places) AS cost,
                       ROUND(origin.amount_currency * holding.quantity / pool.quantity, currency.decimal_places) AS amount,
                       ROW_NUMBER() OVER (PARTITION BY holding.pool_id ORDER BY holding.id DESC) AS position
                  FROM holding
                  JOIN pool ON pool.pool_id = holding.pool_id
                  JOIN res_company company ON company.id = holding.company_id
                  JOIN res_currency company_currency ON company_currency.id = company.currency_id
                  JOIN res_currency display_currency ON display_currency.id = %(display_currency)s
                  JOIN investment_instrument instrument ON instrument.id = holding.instrument_id
             LEFT JOIN res_currency main_currency ON main_currency.id = instrument.currency_id
             LEFT JOIN %(costs)s AS dollar_cost ON dollar_cost.pool_id = holding.pool_id
             LEFT JOIN %(values)s AS value
                       ON value.company_id = holding.company_id AND value.instrument_id = holding.instrument_id
             LEFT JOIN origin ON origin.pool_id = holding.pool_id
             LEFT JOIN res_currency currency ON currency.id = origin.currency_id
            ), line AS (
                SELECT share.*,
                       cost + CASE WHEN position = 1 THEN pool_cost - SUM(cost) OVER same_pool ELSE 0 END AS line_cost,
                       adjustment + CASE WHEN position = 1 THEN pool_adjustment - SUM(adjustment) OVER same_pool ELSE 0 END
                           AS line_adjustment,
                       amount + CASE WHEN position = 1 THEN pool_amount - SUM(amount) OVER same_pool ELSE 0 END
                           AS line_amount,
                       display + CASE WHEN position = 1 THEN pool_display - SUM(display) OVER same_pool ELSE 0 END
                           AS line_display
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
                   COALESCE(next_rule.old_cost_method, cost_pool.cost_method) AS cost_method,
                   COALESCE(next_rule.old_cost_scope, cost_pool.cost_scope) AS cost_scope,
                   line.quantity,
                   line.line_cost AS cost,
                   line.line_cost + line.line_adjustment AS book_value,
                   line.display_currency_id,
                   line.line_display AS cost_display,
                   line.line_display IS NOT NULL AS has_cost,
                   line.line_display / line.quantity AS unit_cost,
                   line.price_id,
                   line.price,
                   price.currency_id AS price_currency_id,
                   price.date AS price_date,
                   price.source AS price_source,
                   line.market_value,
                   line.market_value IS NOT NULL AS has_market_value,
                   line.market_value - line.line_display AS gain,
                   line.market_value - line.line_display IS NOT NULL AS has_gain,
                   100 * (line.market_value - line.line_display) / NULLIF(line.line_display, 0) AS return_percent,
                   CASE WHEN COUNT(line.market_value) OVER same_company = COUNT(*) OVER same_company
                        THEN 100 * line.market_value / NULLIF(SUM(line.market_value) OVER same_company, 0)
                   END AS portfolio_percent,
                   COUNT(line.market_value) OVER same_company = COUNT(*) OVER same_company AS has_portfolio_percent,
                   line.currency_id,
                   line.line_amount AS amount_currency,
                   line.maturity_date,
                   line.accrued_interest,
                   line.accrued_interest IS NOT NULL AS has_accrued_interest,
                   line.index_adjustment,
                   line.index_adjustment IS NOT NULL AS has_index_adjustment,
                   line.residual_value,
                   line.residual_value IS NOT NULL AS has_residual_value,
                   line.parity,
                   line.parity IS NOT NULL AS has_parity
              FROM line
              JOIN investment_account account ON account.id = line.account_id
              JOIN investment_instrument instrument ON instrument.id = line.instrument_id
              JOIN investment_cost_pool cost_pool ON cost_pool.id = line.pool_id
         -- The rule of the date: the one before the first change after it.
         LEFT JOIN LATERAL (
                       SELECT change.old_cost_method, change.old_cost_scope
                         FROM investment_operation change
                        WHERE change.company_id = line.company_id
                          AND change.instrument_id = line.instrument_id
                          AND change.operation_type = 'cost_change'
                          AND change.state = 'confirmed'
                          AND change.trade_date > %(date)s
                     ORDER BY change.trade_date, change.id
                        LIMIT 1
                   ) next_rule ON TRUE
         LEFT JOIN investment_price price ON price.id = line.price_id
            WINDOW same_company AS (PARTITION BY line.company_id)
        """,
            date=day, values=values, costs=costs,
            display_cost=SQL("pool.cost") if is_company else SQL("dollar_cost.cost"),
            display_currency=SQL("company.currency_id") if is_company else self.env["investment.fx.rate"]._get_dollar().id,
        )

    def _read_group_select(self, aggregate_spec, query):
        """Totals that only make sense for one instrument or one company.

        Adding units of different instruments means nothing: left empty. The
        same for an amount that is missing in any of the lines.
        """
        name, _separator, function = aggregate_spec.partition(":")
        if name in OPTIONAL_AMOUNTS and function == "sum":
            field = self._field_to_sql(self._table, name, query)
            return SQL("CASE WHEN COUNT(%s) = COUNT(*) THEN %s END", field, super()._read_group_select(aggregate_spec, query))
        single = {
            "quantity:sum": "instrument_id", "unit_cost:sum": "instrument_id", "portfolio_percent:sum": "company_id",
            "return_percent:sum": "display_currency_id",
        }
        if aggregate_spec not in single:
            return super()._read_group_select(aggregate_spec, query)
        # The check of the field access is in super.
        total = super()._read_group_select(aggregate_spec, query)
        if aggregate_spec == "unit_cost:sum":
            total = SQL(
                "SUM(%s) / NULLIF(SUM(%s), 0)",
                self._field_to_sql(self._table, "cost_display", query), self._field_to_sql(self._table, "quantity", query),
            )
        elif aggregate_spec == "return_percent:sum":
            gain = self._field_to_sql(self._table, "gain", query)
            total = SQL(
                "CASE WHEN COUNT(%(gain)s) = COUNT(*) THEN 100 * SUM(%(gain)s) / NULLIF(SUM(%(cost)s), 0) END",
                gain=gain, cost=self._field_to_sql(self._table, "cost_display", query))
        same = [self._field_to_sql(self._table, single[aggregate_spec], query)]
        if aggregate_spec == "unit_cost:sum":
            same.append(self._field_to_sql(self._table, "display_currency_id", query))
            total = SQL("CASE WHEN COUNT(%s) = COUNT(*) THEN %s END",
                        self._field_to_sql(self._table, "cost_display", query), total)
        condition = SQL(" AND ").join(SQL("MIN(%s) = MAX(%s)", field, field) for field in same)
        return SQL("CASE WHEN %s THEN %s END", condition, total)

    # ------------------------------------------------------------------
    # Screens
    # ------------------------------------------------------------------
    def action_open_position(self):
        """Position with the date and the currency of the context, and a
        notice of what is missing to value it."""
        self.check_access("read")
        day, display = self._get_position_date(), self._get_display_currency()
        is_today = day == fields.Date.context_today(self)
        names = dict(self._get_currency_names())
        name = _("Position: %(currency)s", currency=names[display]) if display != "company" else _("Position")
        if not is_today:
            name = _("%(position)s at %(date)s", position=name, date=format_date(self.env, day))
        action = {
            **self.env["ir.actions.actions"]._for_xml_id("investment_portfolio.action_investment_position"),
            "display_name": name, "name": name, "target": "main",
            "context": {
                DATE_KEY: False if is_today else fields.Date.to_string(day),
                CURRENCY_KEY: display,
            },
        }
        missing = self._get_missing_message(day, display)
        if not missing:
            return action
        return {
            "type": "ir.actions.client", "tag": "display_notification",
            "params": {"type": "warning", "title": _("Incomplete values"), "message": missing, "next": action},
        }

    @api.model
    def _get_currency_names(self):
        return self.env["investment.position.date"]._fields["currency"]._description_selection(self.env)

    @api.model
    def _get_missing_message(self, day, display):
        # Only the companies of the user, checked by Odoo.
        data = self._get_position_data(day, display, self.env.companies)

        def _names(instruments):
            names = sorted({instrument.ticker or instrument.name for instrument in instruments})
            return ", ".join(names[:10]) + (_(" and %(count)s more", count=len(names) - 10) if len(names) > 10 else "")

        messages = []
        no_price = [item["instrument"] for item in data["values"] if not item["price"]]
        if no_price:
            messages.append(_("Without a valid price: %(names)s.", names=_names(no_price)))
        no_rate = {item["price"].currency_id.name for item in data["values"] if item["price"] and not item["price_rate"]}
        if no_rate:
            messages.append(_("Without a valid exchange rate: %(names)s.", names=", ".join(sorted(no_rate))))
        if any(not item["display_rate"] for item in data["values"]):
            messages.append(_("There is no valid rate of the dollar for the date."))
        pools = self.env["investment.cost.pool"].sudo().browse([pool for pool, cost in data["costs"].items() if cost is None])
        if pools:
            messages.append(_("Without the dollar of the purchase date: %(names)s.", names=_names(pools.instrument_id)))
        waiting = self.env["investment.operation"]._get_waiting_for([
            ("company_id", "in", self.env.companies.ids), ("trade_date", "<=", day)])
        if waiting:
            messages.append(_(
                "There are operations waiting for the close, not included: %(names)s.", names=_names(waiting.instrument_id)))
        return " ".join(messages)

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
                "|", "|", ("account_id", "=", self.account_id.id), ("operation_type", "in", ("split", "cost_change")), ("dest_account_id", "=", self.account_id.id),
            ],
            "context": {"create": False},
        }


class InvestmentPositionDate(models.TransientModel):
    _name = "investment.position.date"
    _description = "Investment position at a date"

    date = fields.Date(required=True, default=fields.Date.context_today)
    currency = fields.Selection(DISPLAY_CURRENCIES, required=True, default="company")

    def action_open_position(self):
        self.ensure_one()
        self.check_access("read")
        if self.date > fields.Date.context_today(self):
            raise UserError(_("Choose today or a past date."))
        return self.env["investment.position.report"].with_context(**{
            DATE_KEY: fields.Date.to_string(self.date), CURRENCY_KEY: self.currency,
        }).action_open_position()
