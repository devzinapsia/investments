from . import models


def uninstall_hook(env):
    """Remove the sequences created for each company."""
    env["ir.sequence"].sudo().search([("code", "=", "investment.operation")]).unlink()
