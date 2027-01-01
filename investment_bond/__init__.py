from . import models


def post_init_hook(env):
    """Only once: the users can change the catalog later."""
    env["investment.market.catalog"]._load_shipped_bonds()


def uninstall_hook(env):
    """The holdings, their documents and their operations stay in the base
    module, as ordinary instruments. Their types are detached, so the module
    can be installed again.
    """
    env.flush_all()
    # In SQL: the models of the module refuse this change while it is installed.
    env.cr.execute("""
        UPDATE investment_instrument_type kind
           SET behavior = 'quantity', code = kind.code || '_' || kind.id
         WHERE kind.behavior = 'bond'
           AND EXISTS (SELECT 1 FROM investment_instrument instrument WHERE instrument.type_id = kind.id)
     RETURNING kind.id
    """)
    used = [row[0] for row in env.cr.fetchall()]
    env.invalidate_all()
    env["ir.model.data"].sudo().search([
        ("module", "=", "investment_bond"), ("model", "=", "investment.instrument.type"), ("res_id", "in", used),
    ]).unlink()
