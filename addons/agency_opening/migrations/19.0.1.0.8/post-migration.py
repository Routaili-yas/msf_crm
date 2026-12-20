from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    stage_names = {
        "stage_agency_next": "Franchise formée",
        "stage_agency_final": "Franchise validée",
        "stage_agency_active": "Finalisé",
    }
    for xmlid, name in stage_names.items():
        stage = env.ref(f"agency_opening.{xmlid}")
        stage.write({"name": name})
