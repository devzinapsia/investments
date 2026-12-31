"""Units of the investments, also the big ones.

``float_round`` adds an epsilon that, from about 280 million units on, is
bigger than half of the sixth decimal: 1,000,000,000 becomes
1,000,000,000.000001. The value would be stored like that, and grow each time
it is rounded.
"""
from decimal import ROUND_HALF_UP, Decimal

from odoo import fields
from odoo.tools import float_compare, float_repr, float_round

# Below it, float_round is right and nothing changes.
BIG_QUANTITY = 1e8


def round_quantity(value, digits):
    if abs(value) < BIG_QUANTITY:
        return float_round(value, precision_digits=digits)
    # The shortest text of the float, without its binary noise.
    return float(Decimal(repr(float(value))).quantize(Decimal(1).scaleb(-digits), ROUND_HALF_UP))


def compare_quantity(value, other, digits):
    """:return: -1, 0 or 1"""
    size = max(abs(value), abs(other))
    if size < BIG_QUANTITY:
        return float_compare(value, other, precision_digits=digits)
    delta = round_quantity(value, digits) - round_quantity(other, digits)
    # Half a unit, or the noise of adding floats of that size if it is bigger.
    if abs(delta) <= max(0.5 * 10 ** -digits, size * 2 ** -51):
        return 0
    return -1 if delta < 0 else 1


class Quantity(fields.Float):
    """Float for units. For Odoo, its type is still float."""

    def convert_to_column(self, value, record, values=None, validate=True):
        digits = self.get_digits(record.env)[1]
        return float_repr(round_quantity(float(value or 0.0), digits), precision_digits=digits)

    def convert_to_cache(self, value, record, validate=True):
        return round_quantity(float(value or 0.0), self.get_digits(record.env)[1])
