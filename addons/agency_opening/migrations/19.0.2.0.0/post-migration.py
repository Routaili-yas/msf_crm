from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    leads = env["crm.lead"].with_context(active_test=False).search([("is_agency_opening", "=", True)])
    for lead in leads:
        vals = {}
        # Les dossiers déjà au-delà de la qualification gardent leur responsable comme commercial.
        if lead.agency_status not in ("new", "qualification", "non_qualified") and lead.user_id:
            vals["agency_commercial_id"] = lead.user_id.id
        if lead.agency_status == "new" and lead.user_id:
            vals["agency_sales_id"] = lead.user_id.id
        if vals:
            lead.with_context(agency_workflow=True, mail_notrack=True, tracking_disable=True).write(vals)
