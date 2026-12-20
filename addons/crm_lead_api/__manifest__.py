{
    "name": "CRM Lead API",
    "version": "19.0.1.1.0",
    "summary": "API REST authentifiée (clé d'API) pour créer des leads d'ouverture d'agence",
    "category": "Sales/CRM",
    "author": "Maymouna Services Financiers",
    "license": "LGPL-3",
    "depends": ["crm", "utm", "agency_opening", "crm_web_form"],
    "data": [
        "security/security.xml",
        "data/api_data.xml",
        "views/crm_lead_views.xml",
    ],
    "installable": True,
    "application": False,
}
