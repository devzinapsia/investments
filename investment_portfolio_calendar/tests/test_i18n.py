from odoo.tests import TransactionCase, tagged

from odoo.addons.investment_portfolio.tests.common import TranslationChecks


@tagged("post_install", "-at_install")
class TestTranslations(TranslationChecks, TransactionCase):
    module = "investment_portfolio_calendar"
    sample = ("Company: %(company)s", "Compañía: %(company)s")
