from collections import defaultdict
from datetime import datetime

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL, format_date

from .investment_cost_pool import QUANTITY_PRECISION
from .investment_fx_rate import RATE_TYPES
from .investment_quote_mixin import QUOTE_SOURCES
from .res_company import COST_METHODS, COST_SCOPES

DATE_KEY = "investment_position_date"
CURRENCY_KEY = "investment_position_currency"
DISPLAY_CURRENCIES = [("company", "Local currency"), ("official", "Official dollar"), *RATE_TYPES]
# Totals left empty when a line does not have the value.
OPTIONAL_AMOUNTS = ("market_value", "cost_display", "gain")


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
    portfolio_percent = fields.Float(
        string="% of portfolio", digits=(16, 2), readonly=True, aggregator="sum",
        help="Over the market value of the company at that date, whatever the filters are. Empty if any price is missing.",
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
        """Company currency per unit of the currency of the price. Extension
        point: prices in other currency always go through the official rate."""
        return self.env["investment.fx.rate"]._get_rates(company, "official", [day], price.currency_id).get(day)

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
            display_rate = 1.0 if display == "company" else Rate._get_rates(company, display, [day]).get(day)
            price_rates = {}
            for instrument in instruments:
                price = prices.get(instrument)
                if price and price.currency_id not in price_rates:
                    price_rates[price.currency_id] = self._get_price_rate(price, company, day)
                data["values"].append({
                    "company": company, "instrument": instrument, "price": price,
                    "price_rate": price and price_rates[price.currency_id], "display_rate": display_rate,
                })
            if display != "company":
                data["costs"].update(self._get_dollar_costs(company, instruments, day, display))
        return data

    @api.model
    def _get_dollar_costs(self, company, instruments, day, display):
        """Cost of each pool with every purchase at the rate of its own date.

        :return: dict {pool id: cost}, empty if the rate of a purchase that is
            still in the holding is missing
        """
        lines = self.env["investment.ledger"].sudo().search([
            ("company_id", "=", company.id), ("instrument_id", "in", instruments.ids), ("date", "<=", day),
            ("reversal_of_id", "=", False), ("reversal_ids", "=", False),
        ], order="id")
        purchases = lines.operation_id.filtered(lambda op: op.operation_type in ("buy", "opening"))
        dates = {operation.id: operation.acquisition_date or operation.trade_date for operation in purchases}
        rates = self.env["investment.fx.rate"]._get_rates(company, display, dates.values())
        costs = {}
        fifo = lines.pool_id.filtered(lambda pool: pool.cost_method == "fifo")
        if fifo:
            costs.update(self._get_dollar_costs_fifo(company, fifo, lines.operation_id, display))
        quantities = defaultdict(float)
        for operation, op_lines in lines.filtered(lambda line: line.pool_id not in fifo).grouped("operation_id").items():
            moved = None  # dollars that a transfer takes to other pool
            # The pool that gives goes first.
            for pool, pool_lines in sorted(
                    op_lines.grouped("pool_id").items(), key=lambda item: sum(item[1].mapped("quantity"))):
                quantity = pool._round_quantity(sum(pool_lines.mapped("quantity")))
                before, cost = quantities[pool.id], costs.get(pool.id, 0.0)
                if not quantity:
                    continue  # a transfer inside a unified pool
                quantities[pool.id] = pool._round_quantity(before + quantity)
                if not quantities[pool.id]:
                    moved, costs[pool.id] = cost, 0.0
                elif quantity < 0:
                    moved = cost and cost * -quantity / before
                    costs[pool.id] = cost if cost is None else cost - moved
                else:
                    if operation.id in dates:
                        rate = rates.get(dates[operation.id])
                        added = sum(pool_lines.mapped("cost")) / rate if rate else None
                    else:
                        added = moved
                    # An unknown cost stays so until the holding is sold out.
                    costs[pool.id] = None if added is None or cost is None else cost + added
        return costs

    @api.model
    def _get_dollar_costs_fifo(self, company, pools, operations, display):
        """With FIFO, each lot knows its date and what was taken from it. The
        lots of a transfer keep the date of their purchase."""
        lots = self.env["investment.lot"].sudo().search([
            ("pool_id", "in", pools.ids), ("operation_id", "in", operations.ids)])
        rates = self.env["investment.fx.rate"]._get_rates(company, display, lots.mapped("date"))
        taken = defaultdict(lambda: [0.0, 0.0])
        for lot, quantity, cost in self.env["investment.lot.consumption"].sudo()._read_group([
            ("lot_id", "in", lots.ids), ("operation_id", "in", operations.ids), ("reversed", "=", False),
        ], ["lot_id"], ["quantity:sum", "cost:sum"]):
            taken[lot.id] = [quantity, cost]
        costs = dict.fromkeys(pools.ids, 0.0)
        for lot in lots:
            quantity, cost = taken[lot.id]
            if lot.pool_id._compare_quantity(lot.initial_quantity, quantity) <= 0:
                continue
            rate = rates.get(lot.date)
            if not rate or costs[lot.pool_id.id] is None:
                costs[lot.pool_id.id] = None
            else:
                costs[lot.pool_id.id] += (lot.cost - cost) / rate
        return costs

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
             item["price"] and item["price"].price, item["price_rate"], item["display_rate"]]
            for item in data["values"]
        ], {"company_id": "int", "instrument_id": "int", "price_id": "int", "price": "numeric", "price_rate": "numeric",
            "display_rate": "numeric"})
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
                       display_currency.id AS display_currency_id,
                       ROUND(%(display_cost)s, display_currency.decimal_places) AS pool_display,
                       ROUND(%(display_cost)s * holding.quantity / pool.quantity, display_currency.decimal_places) AS display,
                       value.price_id,
                       value.price,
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
             LEFT JOIN %(costs)s AS dollar_cost ON dollar_cost.pool_id = holding.pool_id
             LEFT JOIN %(values)s AS value
                       ON value.company_id = holding.company_id AND value.instrument_id = holding.instrument_id
             LEFT JOIN origin ON origin.pool_id = holding.pool_id
             LEFT JOIN res_currency currency ON currency.id = origin.currency_id
            ), line AS (
                SELECT share.*,
                       cost + CASE WHEN position = 1 THEN pool_cost - SUM(cost) OVER same_pool ELSE 0 END AS line_cost,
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
                   cost_pool.cost_method,
                   cost_pool.cost_scope,
                   line.quantity,
                   line.line_cost AS cost,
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
                   line.line_amount AS amount_currency
              FROM line
              JOIN investment_account account ON account.id = line.account_id
              JOIN investment_instrument instrument ON instrument.id = line.instrument_id
              JOIN investment_cost_pool cost_pool ON cost_pool.id = line.pool_id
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
            messages.append(_("Without a valid official rate: %(names)s.", names=", ".join(sorted(no_rate))))
        if any(not item["display_rate"] for item in data["values"]):
            messages.append(_("There is no valid rate of the dollar for the date."))
        pools = self.env["investment.cost.pool"].sudo().browse([pool for pool, cost in data["costs"].items() if cost is None])
        if pools:
            messages.append(_("Without the dollar of the purchase date: %(names)s.", names=_names(pools.instrument_id)))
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
                "|", ("account_id", "=", self.account_id.id), ("dest_account_id", "=", self.account_id.id),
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
