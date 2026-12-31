from . import models


def uninstall_hook(env):
    """The events have amounts, and nobody would update them any more."""
    env["investment.calendar.entry"].sudo().search([])._drop()
