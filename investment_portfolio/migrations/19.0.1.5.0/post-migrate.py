from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Prices belong to a listing: create the one of the ticker where missing."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    instruments = env["investment.instrument"].with_context(active_test=False).search([
        ("listing_ids", "=", False), ("ticker", "!=", False)])
    env["investment.instrument.listing"].create([{
        "instrument_id": instrument.id, "code": instrument.ticker, "currency_id": instrument.currency_id.id,
    } for instrument in instruments])
