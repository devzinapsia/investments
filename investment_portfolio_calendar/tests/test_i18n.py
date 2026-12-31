import re
from pathlib import Path

from odoo.tests import TransactionCase, tagged
from odoo.tools.translate import CodeTranslations

I18N = Path(__file__).resolve().parents[1] / "i18n"


@tagged("post_install", "-at_install")
class TestTranslations(TransactionCase):

    def _entries(self, name):
        for block in (I18N / name).read_text(encoding="utf-8").strip().split("\n\n")[1:]:
            yield block

    def test_no_empty_translation(self):
        for name in ("es.po", "es_AR.po"):
            for block in self._entries(name):
                self.assertFalse(re.search(r'^msgstr ""\Z', block, re.M), "%s: %s" % (name, block))

    def test_same_terms_in_every_file(self):
        terms = [
            {re.search(r"^msgid .*?(?=^msgstr)", block, re.M | re.S).group() for block in self._entries(name)}
            for name in ("investment_portfolio_calendar.pot", "es.po", "es_AR.po")
        ]
        self.assertEqual(terms[0], terms[1])
        self.assertEqual(terms[0], terms[2])

    def test_python_strings_are_translated_at_run_time(self):
        for lang in ("es", "es_AR"):
            translations = CodeTranslations().get_python_translations("investment_portfolio_calendar", lang)
            self.assertEqual(translations.get("Company: %(company)s"), "Compañía: %(company)s")
