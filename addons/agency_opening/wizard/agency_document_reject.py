from odoo import _, fields, models
from odoo.exceptions import UserError


class AgencyDocumentRejectWizard(models.TransientModel):
    _name = "agency.document.reject.wizard"
    _description = "Motif de rejet ou de complément d'une pièce"

    lead_id = fields.Many2one("crm.lead", required=True)
    document_id = fields.Many2one(
        "agency.lead.document", domain="[('lead_id', '=', lead_id)]"
    )
    reason = fields.Text(string="Motif / pièces à compléter", required=True)

    def action_confirm(self):
        if not self.env.user.has_group("agency_opening.group_agency_adv"):
            raise UserError(_("Cette action est réservée au Service ADV."))
        self.ensure_one()
        reason = (self.reason or "").strip()
        if not reason:
            raise UserError(_("Le motif du rejet ou du complément est obligatoire."))
        if self.document_id:
            if self.document_id.lead_id != self.lead_id:
                raise UserError(_("La pièce sélectionnée n'appartient pas à ce dossier."))
            self.document_id.action_reject_document(reason)
        else:
            self.lead_id._agency_return_documents(reason)
        return {"type": "ir.actions.act_window_close"}
