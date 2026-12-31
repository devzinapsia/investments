from odoo.tests import TransactionCase, tagged

from .common import TranslationChecks


@tagged("post_install", "-at_install")
class TestTranslations(TranslationChecks, TransactionCase):
    module = "investment_portfolio"
    sample = ("Journal added", "Diario agregado")
