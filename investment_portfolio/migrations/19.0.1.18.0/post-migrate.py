from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """The measurement method is now kept in each holding. The ones that exist
    take the method their profile has today, which is the one they use."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    for pool in env["investment.cost.pool"].search([]):
        profile = pool.instrument_id._get_effective_parameter("profile_id", pool.company_id)[0]
        if profile and pool.measurement_method != profile.measurement_method:
            pool.measurement_method = profile.measurement_method
