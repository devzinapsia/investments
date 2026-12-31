{
    "name": "Inversiones: calendario",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "summary": "Vencimientos de plazos fijos y pagos de bonos en el calendario de las personas elegidas, con alarma",
    "author": "Zinapsia",
    "website": "https://www.zinapsia.com",
    "license": "AGPL-3",
    "depends": [
        "investment_portfolio",
        "calendar",
    ],
    "data": [
        "security/investment_calendar_security.xml",
        "security/ir.model.access.csv",
        "data/ir_cron_data.xml",
        "views/investment_settings_views.xml",
    ],
    "uninstall_hook": "uninstall_hook",
    "installable": True,
    "auto_install": True,
}
