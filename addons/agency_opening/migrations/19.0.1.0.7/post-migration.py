from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    stages = env["crm.stage"]
    stage_finalized = env.ref("agency_opening.stage_agency_next")
    stage_trained = env.ref("agency_opening.stage_agency_final")
    stage_validated = env.ref("agency_opening.stage_agency_active")

    stage_finalized.write({"name": "Finalisé", "sequence": 100, "is_won": False})
    stage_trained.write({"name": "Franchise formée", "sequence": 110, "is_won": False})
    stage_validated.write(
        {"name": "Franchise validée", "sequence": 120, "is_won": True}
    )

    env["ir.model.data"].search(
        [
            ("module", "=", "agency_opening"),
            ("name", "in", ["stage_agency_next", "stage_agency_final", "stage_agency_active"]),
            ("model", "=", "crm.stage"),
        ]
    ).write({"noupdate": False})

    duplicate_finalized_stages = stages.search(
        [
            ("id", "not in", [stage_finalized.id, stage_trained.id, stage_validated.id]),
            ("name", "=", "Finalisé"),
            ("is_won", "=", True),
        ]
    )
    for duplicate in duplicate_finalized_stages:
        references = env["ir.model.data"].search_count(
            [("model", "=", "crm.stage"), ("res_id", "=", duplicate.id)]
        )
        if references:
            continue
        cr.execute(
            "UPDATE crm_lead SET stage_id = %s WHERE stage_id = %s",
            [stage_finalized.id, duplicate.id],
        )
        duplicate.unlink()
