from odoo import _, fields, models
from odoo.exceptions import UserError


class AgencyLeadRefusalWizard(models.TransientModel):
    _name = "agency.lead.refusal.wizard"
    _description = "Motif : non-qualification ou refus du comité"

    lead_id = fields.Many2one("crm.lead", required=True)
    action = fields.Selection(
        [("non_qualify", "Lead non qualifié"), ("committee_refuse", "Refus du comité")],
        required=True,
        default="non_qualify",
    )
    motif = fields.Text(string="Motif", required=True)

    def action_confirm(self):
        self.ensure_one()
        motif = (self.motif or "").strip()
        if not motif:
            raise UserError(_("Le motif est obligatoire."))
        if self.action == "non_qualify":
            self.lead_id._agency_non_qualify(motif)
        else:
            self.lead_id._agency_committee_vote("refuse", motif)
        return {"type": "ir.actions.act_window_close"}
