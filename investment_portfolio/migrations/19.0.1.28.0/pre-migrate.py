from odoo.tools.sql import table_exists


def migrate(cr, version):
    """The catalog can be edited now. Its rows no longer come from a data file
    of each update, which would delete them or undo the changes."""
    if table_exists(cr, "investment_market_catalog"):
        cr.execute("UPDATE ir_model_data SET noupdate = TRUE WHERE model = 'investment.market.catalog'")
        cr.execute("ALTER TABLE investment_market_catalog ADD COLUMN IF NOT EXISTS source varchar")
        cr.execute("UPDATE investment_market_catalog SET source = 'module' WHERE source IS NULL")
    # The assistant to import indexes no longer exists: only temporary rows.
    cr.execute("DROP TABLE IF EXISTS investment_index_import_line, investment_index_import")
