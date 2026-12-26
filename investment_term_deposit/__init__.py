from . import models


def uninstall_hook(env):
    """The holdings, their documents and their operations stay in the base
    module. Their instruments become ordinary ones, so they can still be sold
    by hand, and their type is detached, so the module can be installed again.
    """
    env["ir.sequence"].sudo().search([("code", "=", "investment.term.deposit")]).unlink()
    env.flush_all()
    # In SQL: the models of the module refuse these changes while it is installed.
    env.cr.execute("""
        UPDATE investment_instrument instrument
           SET is_managed = FALSE
          FROM investment_instrument_type kind
         WHERE kind.id = instrument.type_id AND kind.behavior = 'deposit'
    """)
    env.cr.execute("""
        UPDATE investment_instrument_type kind
           SET behavior = 'quantity', code = kind.code || '_' || kind.id
         WHERE kind.behavior = 'deposit'
           AND EXISTS (SELECT 1 FROM investment_instrument instrument WHERE instrument.type_id = kind.id)
     RETURNING kind.id
    """)
    used = [row[0] for row in env.cr.fetchall()]
    env.invalidate_all()
    env["ir.model.data"].sudo().search([
        ("module", "=", "investment_term_deposit"), ("model", "=", "investment.instrument.type"), ("res_id", "in", used),
    ]).unlink()
