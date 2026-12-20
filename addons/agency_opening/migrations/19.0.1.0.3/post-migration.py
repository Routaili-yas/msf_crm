from odoo import SUPERUSER_ID, api
from odoo.exceptions import UserError


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    xmlid = env["ir.model.data"].search(
        [
            ("module", "=", "agency_opening"),
            ("name", "=", "stage_agency_active"),
            ("model", "=", "crm.stage"),
        ],
        limit=1,
    )
    if xmlid and env["crm.stage"].browse(xmlid.res_id).exists():
        return

    active_stage = env["crm.stage"].search(
        [("name", "=", "Finalisé"), ("is_won", "=", True)],
        order="sequence desc, id desc",
        limit=1,
    )
    if not active_stage:
        raise UserError(
            "Impossible de réparer la référence de l'étape CRM « Finalisé »."
        )

    values = {
        "module": "agency_opening",
        "name": "stage_agency_active",
        "model": "crm.stage",
        "res_id": active_stage.id,
        "noupdate": True,
    }
    if xmlid:
        xmlid.write(values)
    else:
        env["ir.model.data"].create(values)
