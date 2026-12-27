def migrate(cr, version):
    """The amount collected is now kept in the deposit. Until now every deposit
    was a traditional one, collected with the interest of its certificate."""
    cr.execute("""
        UPDATE investment_term_deposit
           SET settled_interest = interest, settled_adjustment = 0
         WHERE sale_operation_id IS NOT NULL AND state = 'collected'
    """)
