from . import models


def post_init_hook(env):
    """Only once: the users can change the catalog later."""
    env["investment.market.catalog"]._load_shipped_rows()


def uninstall_hook(env):
    """Remove the sequences created for each company."""
    env["ir.sequence"].sudo().search([("code", "in", ("investment.operation", "investment.valuation"))]).unlink()
