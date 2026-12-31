from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """From a version before the catalog: only the installation loads it."""
    catalog = api.Environment(cr, SUPERUSER_ID, {})["investment.market.catalog"]
    if not catalog.search_count([("source", "=", "module")], limit=1):
        catalog._load_shipped_rows()
