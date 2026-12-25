def migrate(cr, version):
    """The operations confirmed before this version have no VAT: their total is
    the net amount. The ORM only calculates the amounts of the drafts."""
    cr.execute("""
        UPDATE investment_operation
           SET tax_amount = 0, total_amount = net_amount
         WHERE state != 'draft'
    """)
