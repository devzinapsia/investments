from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """The bonds of the catalog are loaded only once: here, or at the installation."""
    api.Environment(cr, SUPERUSER_ID, {})["investment.market.catalog"]._load_shipped_bonds()
