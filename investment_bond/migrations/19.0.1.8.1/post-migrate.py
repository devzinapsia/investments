def migrate(cr, version):
    """The previous version gave every company the national calendar, which
    lacks some bank holidays and could move the date of the CER."""
    cr.execute("UPDATE res_company SET investment_holiday_source = 'bcra' WHERE investment_holiday_source = 'interior'")
