{
    "name": "Inversiones: bonos",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "summary": "Bonos, obligaciones negociables y letras: cronograma de pagos, valor residual, interés corrido y paridad",
    "author": "Zinapsia",
    "website": "https://www.zinapsia.com",
    "license": "AGPL-3",
    "depends": [
        "investment_portfolio",
    ],
    "data": [
        "security/investment_bond_security.xml",
        "security/ir.model.access.csv",
        "data/investment_instrument_type_data.xml",
        "views/investment_bond_schedule_views.xml",
        "views/investment_bond_import_views.xml",
        "views/investment_instrument_views.xml",
        "views/investment_position_views.xml",
    ],
    "uninstall_hook": "uninstall_hook",
    "installable": True,
    "auto_install": False,
}
