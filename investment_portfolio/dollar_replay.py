from collections import defaultdict


class DollarReplay:
    """Cost in dollars of the pools of a company, following its operations one
    by one. It only reads the records it is given.

    ``state`` is {pool id: {lot id, or None with the average: [cost, cost in
    dollars]}}. The dollars are None when they are unknown.
    """

    def __init__(self, currency, methods):
        """:param methods: cost method of each instrument at the beginning"""
        self.is_zero = currency.is_zero
        self.methods = methods
        self.state = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
        self.sold = {}

    def is_fifo(self, operation):
        return self.methods[operation.instrument_id] == "fifo"

    def take(self, pool_id, key, cost):
        """:return: dollars of a part of the cost"""
        entry = self.state[pool_id][key]
        dollars = entry[1]
        if self.is_zero(entry[0] - cost):
            # Sold out: an unknown cost does not reach the next purchase.
            self.state[pool_id].pop(key)
        elif dollars is not None:
            dollars *= cost / entry[0]
            entry[1] -= dollars
        entry[0] -= cost
        return dollars

    def put(self, pool_id, key, cost, dollars):
        entry = self.state[pool_id][key]
        entry[0] += cost
        entry[1] = None if dollars is None or entry[1] is None else entry[1] + dollars

    def acquire(self, operation, lines, rate, paid=None):
        """:param paid: dollars of the purchase, instead of its cost at the rate"""
        cost = sum(lines.mapped("cost"))
        dollars = cost / rate if rate else None
        self.put(
            lines.pool_id.id, operation.lot_ids.id if self.is_fifo(operation) else None, cost,
            dollars if paid is None else paid)

    def amortize(self, operation, lines):
        """The part of the cost of a payment goes away; what is left keeps its
        dollars."""
        if self.is_fifo(operation):
            parts = [(item.lot_id.pool_id.id, item.lot_id.id, item.cost) for item in self._get_consumptions(operation)]
        else:
            parts = [(line.pool_id.id, None, -line.cost) for line in lines]
        for pool_id, key, cost in parts:
            if not self.is_zero(cost):
                self.take(pool_id, key, cost)

    def move(self, operation, lines):
        """Sales, transfers and changes of the cost rule."""
        moved = self._take_consumed(operation, lines)
        if operation.operation_type == "sell":
            self.sold[operation] = None if None in moved.values() else sum(moved.values())
        if operation.operation_type == "cost_change":
            self.methods[operation.instrument_id] = operation.new_cost_method
        self._put_created(operation, lines, moved)

    def _get_consumptions(self, operation):
        return operation.consumption_ids.filtered(lambda item: not item.reversed)

    def _take_consumed(self, operation, lines):
        """:return: dict {lot: dollars taken from it}"""
        moved, is_fifo = {}, self.is_fifo(operation)
        for pool, items in self._get_consumptions(operation).grouped(lambda item: item.lot_id.pool_id).items():
            if is_fifo:
                moved.update({item.lot_id: self.take(pool.id, item.lot_id.id, item.cost) for item in items})
                continue
            cost = -sum(lines.filtered(lambda line, pool=pool: line.pool_id == pool and line.quantity < 0).mapped("cost"))
            dollars, quantity = self.take(pool.id, None, cost), sum(items.mapped("quantity"))
            moved.update({item.lot_id: dollars and dollars * item.quantity / quantity for item in items})
        return moved

    def _put_created(self, operation, lines, moved):
        """The new lots share the dollars of the one they come from."""
        is_fifo = self.is_fifo(operation)
        quantities = defaultdict(float)
        for lot in operation.lot_ids:
            quantities[lot.origin_lot_id] += lot.initial_quantity
        for pool, lots in operation.lot_ids.grouped("pool_id").items():
            cost = sum(lines.filtered(lambda line, pool=pool: line.pool_id == pool and line.quantity > 0).mapped("cost"))
            for lot in lots:
                dollars = moved[lot.origin_lot_id]
                self.put(
                    pool.id, lot.id if is_fifo else None, lot.cost if is_fifo else cost / len(lots),
                    dollars and dollars * lot.initial_quantity / quantities[lot.origin_lot_id])

    def get_cost(self, pool):
        dollars = [entry[1] for entry in self.state[pool.id].values()]
        return None if None in dollars else sum(dollars)
