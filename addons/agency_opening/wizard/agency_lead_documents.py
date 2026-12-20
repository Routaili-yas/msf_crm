from odoo import _, fields, models
from odoo.exceptions import UserError


class AgencyLeadDocumentsWizard(models.TransientModel):
    _name = "agency.lead.documents.wizard"
    _description = "Téléchargement de l'accord de principe et du contrat"

    lead_id = fields.Many2one("crm.lead", required=True, readonly=True)
    principle_attachment_id = fields.Many2one(related="lead_id.principle_attachment_id")
    contract_attachment_id = fields.Many2one(related="lead_id.contract_attachment_id")

    def _download(self, attachment):
        if not attachment:
            raise UserError(_("Le document n'est pas disponible."))
        return {
            "type": "ir.actions.act_url",
            "url": "/web/content/%s?download=true" % attachment.id,
            "target": "self",
        }

    def action_download_principle(self):
        self.ensure_one()
        return self._download(self.principle_attachment_id)

    def action_download_contract(self):
        self.ensure_one()
        return self._download(self.contract_attachment_id)

    def action_regenerate(self):
        self.ensure_one()
        self.lead_id.action_agency_regenerate_documents()
        return self.lead_id.action_agency_open_documents()
