from datetime import date

from odoo import _, models
from odoo.exceptions import UserError
from odoo.tools import float_compare, format_date

from .investment_cost_pool import AMOUNT_FIELDS


class InvestmentOperation(models.Model):
    """What a confirmed operation does to the holding: pools, lots and ledger."""

    _inherit = "investment.operation"

    def _check_available(self, pool):
        """The quantity is controlled per account, with any cost scope."""
        reserved = self._get_reserved_quantity()
        available = pool._round_quantity(
            pool._get_available_quantity(self.company_id, self.instrument_id, self.account_id) - reserved)
        if pool._compare_quantity(self.quantity, available) > 0:
            if reserved:
                raise UserError(_(
                    "%(account)s has %(available)s of %(instrument)s, besides %(reserved)s reserved by sales waiting for "
                    "the close: %(quantity)s cannot be taken from it.",
                    account=self.account_id.display_name, available=available, reserved=reserved,
                    instrument=self.instrument_id.display_name, quantity=self.quantity,
                ))
            raise UserError(_(
                "%(account)s has %(available)s of %(instrument)s: %(quantity)s cannot be taken from it.",
                account=self.account_id.display_name, available=available,
                instrument=self.instrument_id.display_name, quantity=self.quantity,
            ))

    def _are_charges_in_cost(self, profile):
        # sudo: only the method of the holding, of the company of the operation.
        method = self.env["investment.cost.pool"].sudo()._get_measurement(self.company_id, self.instrument_id, profile)
        return (self.operation_type == "buy" and method != "fair_value"
                and self.account_id.charges_mode == "per_operation")

    def _get_charges_company_amount(self):
        """Charges in company currency, without VAT, rounded as in their bill:
        it depends on the rounding method of the company."""
        # sudo: operators cannot read every tax detail. Only a calculation.
        operation = self.sudo()
        Tax = operation.env["account.tax"]
        lines = [Tax._prepare_base_line_for_taxes_computation(
            None, price_unit=charge.amount, quantity=1.0, currency_id=operation.currency_id, rate=1.0 / operation.rate,
            tax_ids=charge.tax_ids, product_id=charge.product_id, partner_id=operation.partner_id,
        ) for charge in operation.charge_ids]
        Tax._add_tax_details_in_base_lines(lines, operation.company_id)
        Tax._round_base_lines_tax_details(lines, operation.company_id)
        return sum(
            line["tax_details"]["total_excluded"] + line["tax_details"]["delta_total_excluded"] for line in lines)

    def _get_acquisition_cost(self, profile):
        """Cost of a purchase: (company currency, currency of the operation).

        The charges are part of the cost unless it is measured at fair value.
        The ones the institution bills apart are always expenses: they are
        not known yet.
        """
        self.ensure_one()
        cost, amount_currency = self.gross_company_amount, self.gross_amount
        if self._are_charges_in_cost(profile):
            cost += self._get_charges_company_amount()
            amount_currency += self.charges_amount
        return self.company_currency_id.round(cost), self.currency_id.round(amount_currency)

    def _get_consumed_cost(self, pool, selected):
        """What the operation takes from the pool. Extension point.

        :param selected: result of ``pool._select_lots``
        :return: see ``pool._get_disposal_cost``
        """
        self.ensure_one()
        return pool._get_disposal_cost(self.quantity, selected)

    def _prepare_ledger_vals(self, movements):
        """Ledger lines of the operation. Extension point.

        :param movements: list of dicts with the pool, account, quantity and costs
        """
        self.ensure_one()
        return [{
            "date": self.trade_date,
            "operation_id": self.id,
            "company_id": self.company_id.id,
            "instrument_id": self.instrument_id.id,
            **movement,
        } for movement in movements]

    def _create_ledger(self, movements):
        # sudo: nobody writes the ledger directly, only a validated operation.
        self.env["investment.ledger"].sudo().create(self._prepare_ledger_vals(movements))

    def _create_lots(self, vals_list):
        # sudo: nobody writes the lots directly, only a validated operation.
        self.env["investment.lot"].sudo().create([{"operation_id": self.id, **vals} for vals in vals_list])

    def _consume_lots(self, selected):
        # sudo: nobody writes the lots directly, only a validated operation.
        for item in selected:
            lot = item["lot"].sudo()
            lot.write({
                "remaining_quantity": lot.pool_id._round_quantity(lot.remaining_quantity - item["quantity"]),
                "remaining_cost": lot.company_currency_id.round(lot.remaining_cost - item["cost"]),
                "remaining_amount_currency": lot.currency_id.round(
                    lot.remaining_amount_currency - item["amount_currency"]),
                "remaining_adjustment": lot.company_currency_id.round(lot.remaining_adjustment - item["adjustment"]),
                "remaining_adjustment_currency": lot.currency_id.round(
                    lot.remaining_adjustment_currency - item["adjustment_currency"]),
            })
        self.env["investment.lot.consumption"].sudo().create([{
            "lot_id": item["lot"].id, "operation_id": self.id, "quantity": item["quantity"],
            **{name: item[name] for name in AMOUNT_FIELDS},
        } for item in selected])

    def _get_opening_adjustment(self, cost):
        """What the holding had already gained at the cut-off date.

        :return: adjustment, the same in the currency of the operation, and
            whether that second amount is unknown
        """
        self.ensure_one()
        if self.operation_type != "opening" or not self.opening_book_value:
            return 0.0, 0.0, False
        adjustment = self.company_currency_id.round(self.opening_book_value - cost)
        if self.is_foreign and adjustment:
            # The price and the exchange rate behind the book value are not known.
            return adjustment, 0.0, True
        return adjustment, adjustment, False

    def _get_lot_values(self, cost, amount_currency):
        """Currency the cost is kept in. Extension point.

        :return: currency, cost in it, its exchange rate and the gap with the
            dollar of the instrument
        """
        self.ensure_one()
        return self.currency_id, amount_currency, self.rate, self._get_dollar_gap()

    def _book_accrual(self, pool, items):
        """Interest earned until the operation, so it is not mixed with its
        result. Cancelling the operation reverses it too.

        :param items: list of dicts with adjustment, adjustment_currency and,
            with FIFO, the lot they belong to
        """
        self.ensure_one()
        totals = {name: sum(item[name] for item in items) for name in ("adjustment", "adjustment_currency")}
        if not any(totals.values()):
            return
        movement = {**totals, "currency_id": pool.currency_id.id}
        self._create_ledger([{"pool_id": pool.id, "account_id": pool.account_id.id, "is_accrual": True, **movement}])
        if pool.cost_method == "fifo":
            for item in items:
                lot = item["lot"]
                lot.write({
                    "remaining_adjustment": lot.company_currency_id.round(lot.remaining_adjustment + item["adjustment"]),
                    "remaining_adjustment_currency": lot.currency_id.round(
                        lot.remaining_adjustment_currency + item["adjustment_currency"])})
            # sudo: nobody writes it directly, only a validated operation.
            self.env["investment.lot.adjustment"].sudo().create([{
                "operation_id": self.id, "lot_id": item["lot"].id, "adjustment": item["adjustment"],
                "adjustment_currency": item["adjustment_currency"]} for item in items])
        pool._apply_movement(movement, "adjust")

    def _process_acquisition(self, pool, profile):
        cost, amount_currency = self._get_acquisition_cost(profile)
        currency, amount_currency, rate, gap = self._get_lot_values(cost, amount_currency)
        adjustment, adjustment_currency, is_mixed = self._get_opening_adjustment(cost)
        self._create_lots([{
            "pool_id": pool.id, "account_id": self.account_id.id,
            "date": self.acquisition_date or self.trade_date,
            "initial_quantity": self.quantity, "remaining_quantity": self.quantity,
            "cost": cost, "remaining_cost": cost, "currency_id": currency.id,
            "amount_currency": amount_currency, "remaining_amount_currency": amount_currency, "rate": rate,
            # With the average it is only in the pool.
            "remaining_adjustment": adjustment if pool.cost_method == "fifo" else 0.0,
            "remaining_adjustment_currency": adjustment_currency if pool.cost_method == "fifo" else 0.0,
            "dollar_gap": gap,
        }])
        movement = {
            "quantity": self.quantity, "cost": cost, "currency_id": currency.id, "amount_currency": amount_currency,
            "adjustment": adjustment, "adjustment_currency": adjustment_currency, "is_adjustment_mixed": is_mixed}
        self._create_ledger([{"pool_id": pool.id, "account_id": self.account_id.id, **movement}])
        pool._apply_movement(movement, "in", self)
        return {"cost_amount": cost, "adjustment_amount": adjustment}

    def _process_sale(self, pool):
        self._check_available(pool)
        selected = pool._select_lots(self.quantity)
        taken = self._get_consumed_cost(pool, selected)
        gap = sum(item["amount_currency"] * item["lot"]._get_pending_gap() for item in selected)
        self._consume_lots(selected)
        self._take_from_pool(pool, taken, self.quantity)
        return self._get_disposal_results(taken, gap, self.gross_company_amount)

    def _get_disposal_results(self, taken, gap, amount):
        """How what was obtained for a part of the holding is explained.

        :param taken: see ``investment.cost.pool._get_disposal_cost``
        :param gap: gap between dollars not booked yet
        :param amount: what was obtained, in company currency
        """
        book_value = taken["cost"] + taken["adjustment"]
        # The exchange difference is shown apart only when the whole cost is
        # in the foreign currency of the sale, and so are its valuations.
        fx_result = gap_result = 0.0
        if self.is_foreign and taken["currency_id"] == self.currency_id.id and not taken["is_adjustment_mixed"]:
            book_currency = taken["amount_currency"] + taken["adjustment_currency"]
            gap_result = self.company_currency_id.round(gap)
            fx_result = self.company_currency_id.round(book_currency * self.rate - book_value - gap_result)
        return {
            "cost_amount": taken["cost"],
            "adjustment_amount": taken["adjustment"],
            "fx_result": fx_result,
            "dollar_gap_result": gap_result,
            "sale_result": self.company_currency_id.round(amount - book_value - fx_result - gap_result),
            "original_result": self.company_currency_id.round(amount - taken["cost"]),
        }

    def _process_payment(self, pool):
        """Income and amortization of a security. The amortization reduces the
        value of the holding and not its units, until the last payment takes
        everything the account has left. The income does not change it, unless
        ``_is_income_in_value``.

        Units sold after the record date are paid too, but there is no value
        to reduce: their amortization is a result. The ones bought after it
        are not paid, so they keep their value.
        """
        available = pool._get_available_quantity(self.company_id, self.instrument_id, self.account_id)
        kept = pool._get_kept_quantities(self.record_date, self.trade_date) if self.record_date else {}
        own = kept.get(self.account_id.id, 0.0) if self.record_date else available
        previous, quantity = self._get_previous_payments(pool), 0.0
        if float_compare(self.amortization_ratio, 1, precision_digits=9) >= 0:
            if pool._compare_quantity(available, own) > 0:
                raise UserError(_(
                    "%(account)s has %(instrument)s bought after the record date of its last payment, which is not paid for "
                    "them. Review the date of those purchases.",
                    account=self.account_id.display_name, instrument=self.instrument_id.display_name))
            quantity = available
            selected = pool._select_lots(quantity)
            taken = pool._get_disposal_cost(quantity, selected)
        else:
            selected, taken = self._get_payment_value(pool, own, previous, sum(kept.values()))
        gap = sum(item["amount_currency"] * item["lot"]._get_pending_gap() for item in selected)
        self._consume_lots(selected)
        self._take_from_pool(pool, taken, quantity)
        amount = self.company_currency_id.round(self.amortization_amount * self.rate)
        if self._is_income_in_value():
            amount += self.company_currency_id.round(self.income_amount * self.rate)
        return self._get_disposal_results(taken, gap, amount)

    def _is_income_in_value(self):
        """Extension point: whether the value of the holding already includes
        the income of a payment, so collecting it is not a result."""
        return False

    def _get_payment_value(self, pool, own, previous, total):
        """What a payment takes from the holding. Extension point.

        :param own: units of the account that are paid and still held
        :param total: the same, for every account of the pool
        :return: see ``investment.cost.pool._get_amortized_cost``
        """
        self.ensure_one()
        return pool._get_amortized_cost(
            min(self.quantity, own), self.amortization_ratio, previous, self.record_date, total, self.trade_date)

    def _get_entitlement_date(self, payment_date):
        """Day from which the units of the operation count for a payment. An
        opening balance brings units the company already had: they count from
        their original purchase, but never for a payment up to the cut-off
        date, which was collected before.
        """
        self.ensure_one()
        if self.operation_type != "opening":
            return self.trade_date
        return date.max if payment_date <= self.trade_date else self.acquisition_date or self.trade_date

    def _get_previous_payments(self, pool):
        """The same payment in the other accounts of a unified cost. Every
        account takes its part of the value the holding had before them."""
        # sudo: payments of the company of the operation, only for their cost.
        previous = self.sudo().search([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id),
            ("operation_type", "=", "payment"), ("trade_date", "=", self.trade_date), ("id", "!=", self.id),
            ("state", "in", ("confirmed", "settled")), ("ledger_ids.pool_id", "=", pool.id),
        ])
        if self.account_id in previous.account_id or (previous and pool.last_operation_id not in previous):
            raise UserError(_(
                "%(holding)s already has a payment of %(date)s.",
                holding=pool.display_name, date=format_date(self.env, self.trade_date)))
        return previous

    def _take_from_pool(self, pool, taken, quantity):
        movement = {
            **taken, "quantity": -quantity, **{name: -taken[name] for name in AMOUNT_FIELDS}}
        self._create_ledger([{"pool_id": pool.id, "account_id": self.account_id.id, **movement}])
        pool._apply_movement(movement, "out" if quantity else "adjust", self)

    def _process_transfer(self, pool, dest_pool):
        self._check_available(pool)
        if pool == dest_pool:
            # Unified cost: only the quantity of each account changes.
            self._create_ledger([
                {"pool_id": pool.id, "account_id": self.account_id.id, "quantity": -self.quantity},
                {"pool_id": pool.id, "account_id": self.dest_account_id.id, "quantity": self.quantity},
            ])
            pool._apply_movement(None, None, self)
            return {}
        selected = pool._select_lots(self.quantity)
        taken = self._get_consumed_cost(pool, selected)
        self._consume_lots(selected)
        # The lots keep their original date, cost and rate.
        self._create_lots([{
            "pool_id": dest_pool.id, "account_id": self.dest_account_id.id, "date": item["lot"].date,
            "origin_lot_id": item["lot"].id,
            "initial_quantity": item["quantity"], "remaining_quantity": item["quantity"],
            "cost": item["cost"], "remaining_cost": item["cost"], "currency_id": item["lot"].currency_id.id,
            "amount_currency": item["amount_currency"], "remaining_amount_currency": item["amount_currency"],
            "remaining_adjustment": item["adjustment"], "remaining_adjustment_currency": item["adjustment_currency"],
            "rate": item["lot"].rate, "dollar_gap": item["lot"]._get_pending_gap(),
        } for item in selected])
        self._take_from_pool(pool, taken, self.quantity)
        movement = {**taken, "quantity": self.quantity}
        self._create_ledger([{"pool_id": dest_pool.id, "account_id": self.dest_account_id.id, **movement}])
        dest_pool._apply_movement(movement, "in", self)
        return {"cost_amount": taken["cost"], "adjustment_amount": taken["adjustment"]}

    def _get_company_pools(self):
        """Pools with operations of the instrument, locked and checked."""
        # sudo: pools, lots and ledger are only written by a validated operation.
        pools = self.env["investment.cost.pool"].sudo().search([
            ("company_id", "=", self.company_id.id), ("instrument_id", "=", self.instrument_id.id),
            ("last_operation_id", "!=", False),
        ], order="id")
        pools._lock()
        if self.state == "draft":
            self._check_chronology(pools)
            self._check_waiting(pools)
            self._prepare_holding(pools)
        return pools

    def _process_split(self):
        """Every account and lot gets its new units. The cost and the book
        value do not change, so there is no entry."""
        pools = self._get_company_pools()
        ratio = self.ratio_new / self.ratio_old
        pools = pools.filtered(lambda pool: pool._compare_quantity(pool.quantity, 0) > 0)
        if not pools:
            raise UserError(_("There is no holding of %(name)s.", name=self.instrument_id.display_name))
        held = self.env["investment.ledger"].sudo()._read_group(
            [("pool_id", "in", pools.ids)], ["pool_id", "account_id"], ["quantity:sum"])
        for pool in pools:
            movements = [{
                "pool_id": pool.id, "account_id": account.id, "currency_id": pool.currency_id.id,
                "is_adjustment_mixed": pool.is_adjustment_mixed,
                "quantity": pool._round_quantity(pool._round_quantity(quantity * ratio) - quantity),
            } for item, account, quantity in held if item == pool and pool._compare_quantity(quantity, 0) > 0]
            if any(pool._compare_quantity(movement["quantity"], 0) == 0 for movement in movements):
                raise UserError(_("The holding of %(name)s is too small for this ratio.", name=pool.display_name))
            change = pool._round_quantity(sum(movement["quantity"] for movement in movements))
            self._create_ledger(movements)
            self._split_lots(pool, change)
            pool._apply_movement({"quantity": change}, "adjust", self)
        return {}

    def _split_lots(self, pool, change):
        """The units added to each lot are kept as a negative consumption, so
        the cancellation gives them back. The last lot takes the rounding."""
        lots = pool.lot_ids.filtered(lambda lot: pool._compare_quantity(lot.remaining_quantity, 0) > 0).sorted("id")
        ratio, pending, vals_list = 1 + change / pool.quantity, change, []
        for lot in lots:
            added = pending
            if lot != lots[-1]:
                added = pool._round_quantity(lot.remaining_quantity * ratio - lot.remaining_quantity)
            pending = pool._round_quantity(pending - added)
            lot.remaining_quantity = pool._round_quantity(lot.remaining_quantity + added)
            vals_list.append({"lot_id": lot.id, "operation_id": self.id, "quantity": -added})
        self.env["investment.lot.consumption"].sudo().create(vals_list)
