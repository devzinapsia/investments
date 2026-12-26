from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """CEDEARs can use MEP and CCL. Every existing holding goes on with the
    official dollar, the only one there was."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    cedear = env.ref("investment_portfolio.instrument_type_cedear", raise_if_not_found=False)
    if cedear:
        cedear.allows_dollar = True
