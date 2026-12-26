from odoo import SUPERUSER_ID, api

NAMES = {"Stock": "Argentine stock", "Acción": "Acción argentina"}


def migrate(cr, version):
    """The stocks are now the Argentine ones, apart from the foreign ones,
    whose type is created by the data file with the CCL dollar."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    stock = env.ref("investment_portfolio.instrument_type_stock", raise_if_not_found=False)
    if stock:
        for lang, _name in env["res.lang"].get_installed():
            item = stock.with_context(lang=lang)
            # A name changed by the user is kept.
            if item.name in NAMES:
                item.name = NAMES[item.name] if not lang.startswith("es") else "Acción argentina"
    env["investment.instrument.type"]._set_foreign_stock_dollar()
