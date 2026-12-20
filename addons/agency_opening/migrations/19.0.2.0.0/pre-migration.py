"""Passage au processus YAFRO : regroupe les anciennes étapes sur les nouvelles.

À qualifier -> Qualification (même enregistrement, renommé)
Complément demandé -> Pièces demandées
Dossier complet / Franchise formée / Franchise validée / Finalisé -> Démarrage
Accord de principe (ancien : décision Direction) -> Comité de validation si non validé
"""


def _stage_id(cr, xmlid):
    cr.execute(
        "SELECT res_id FROM ir_model_data WHERE module = 'agency_opening' AND model = 'crm.stage' AND name = %s",
        (xmlid,),
    )
    row = cr.fetchone()
    return row and row[0]


def migrate(cr, version):
    # Certaines étapes avaient été marquées « noupdate » : on les remet à jour
    # depuis le XML (noms, ordre) et on laisse Odoo supprimer les anciennes.
    cr.execute(
        "UPDATE ir_model_data SET noupdate = false "
        "WHERE module = 'agency_opening' AND model = 'crm.stage'"
    )
    start = _stage_id(cr, "stage_agency_active")
    documents = _stage_id(cr, "stage_agency_documents")
    moves = {
        "stage_agency_complement": (documents, "documents"),
        "stage_agency_complete": (start, "start"),
        "stage_agency_next": (start, "start"),
        "stage_agency_final": (start, "start"),
    }
    for old_xmlid, (new_stage, status) in moves.items():
        old_stage = _stage_id(cr, old_xmlid)
        if old_stage and new_stage:
            cr.execute(
                "UPDATE crm_lead SET stage_id = %s, agency_status = %s WHERE stage_id = %s",
                (new_stage, status, old_stage),
            )
    status_map = {
        "to_qualify": "qualification",
        "agreement": "principle",
        "complement": "documents",
        "complete": "start",
        "next": "start",
        "trained": "start",
        "active": "start",
    }
    for old, new in status_map.items():
        cr.execute("UPDATE crm_lead SET agency_status = %s WHERE agency_status = %s", (new, old))
