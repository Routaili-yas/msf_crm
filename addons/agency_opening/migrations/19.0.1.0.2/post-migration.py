from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    approved_leads = env["crm.lead"].search(
        [
            ("is_agency_opening", "=", True),
            ("accord_direction", "=", "valide"),
        ]
    )
    for lead in approved_leads:
        lead._agency_ensure_required_documents()
