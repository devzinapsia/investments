from odoo.tools import SQL


def migrate(cr, version):
    """There were no valuations before: every adjustment is zero, and the
    result of the sales was already against the original cost."""
    for table, columns in (
        ("investment_cost_pool", ("adjustment", "adjustment_currency")),
        ("investment_ledger", ("adjustment", "adjustment_currency")),
        ("investment_lot", ("remaining_adjustment", "remaining_adjustment_currency")),
        ("investment_lot_consumption", ("adjustment", "adjustment_currency")),
        ("investment_operation", ("adjustment_amount",)),
    ):
        for column in columns:
            cr.execute(SQL(
                "UPDATE %(table)s SET %(column)s = 0 WHERE %(column)s IS NULL",
                table=SQL.identifier(table), column=SQL.identifier(column),
            ))
    cr.execute("""
        UPDATE investment_operation
           SET original_result = gross_company_amount - cost_amount
         WHERE operation_type = 'sell' AND state != 'draft'
    """)
