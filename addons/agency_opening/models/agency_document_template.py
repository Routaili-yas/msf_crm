from markupsafe import Markup, escape

from odoo import fields, models

PLACEHOLDERS = {
    "{{client_nom}}": "Nom et prénom du porteur de projet",
    "{{societe}}": "Société du porteur de projet",
    "{{fonction}}": "Fonction",
    "{{telephone}}": "Téléphone",
    "{{email}}": "Email",
    "{{adresse}}": "Adresse",
    "{{ville}}": "Ville (secteur, sinon ville de l'adresse)",
    "{{zone}}": "Zone (ZT)",
    "{{region}}": "Région",
    "{{commercial}}": "Commercial en charge",
    "{{date}}": "Date du jour",
    "{{date_accord}}": "Date de l'accord de principe",
    "{{reference}}": "Référence du dossier",
    "{{entreprise}}": "Nom de votre société (société Odoo)",
}


class AgencyDocumentTemplate(models.Model):
    _name = "agency.document.template"
    _description = "Modèle de document d'ouverture d'agence"

    name = fields.Char(string="Nom", required=True)
    code = fields.Char(required=True, readonly=True)
    body = fields.Html(string="Texte du document", sanitize_style=True)
    placeholder_help = fields.Html(compute="_compute_placeholder_help", string="Champs disponibles")

    _code_unique = models.Constraint("UNIQUE(code)", "Ce modèle existe déjà.")

    def _compute_placeholder_help(self):
        rows = Markup("").join(
            Markup("<tr><td><code>%s</code></td><td>%s</td></tr>") % (key, label)
            for key, label in PLACEHOLDERS.items()
        )
        for template in self:
            template.placeholder_help = Markup('<table class="table table-sm">%s</table>') % rows

    def _render_for_lead(self, lead):
        """Remplace les champs {{...}} par les données du lead (valeurs échappées)."""
        self.ensure_one()
        lang_date = lambda d: d.strftime("%d/%m/%Y") if d else ""
        values = {
            "{{client_nom}}": lead.contact_name or "",
            "{{societe}}": lead.partner_name or "",
            "{{fonction}}": lead.function or "",
            "{{telephone}}": lead.phone or "",
            "{{email}}": lead.email_from or "",
            "{{adresse}}": " ".join(filter(None, [lead.street, lead.street2, lead.zip, lead.city])),
            "{{ville}}": lead.agency_city_id.name or lead.city or "",
            "{{zone}}": lead.agency_zone_id.name or "",
            "{{region}}": lead.agency_region_id.name or "",
            "{{commercial}}": lead.agency_commercial_id.name or "",
            "{{date}}": lang_date(fields.Date.context_today(lead)),
            "{{date_accord}}": lang_date(lead.principle_date),
            "{{reference}}": str(lead.id),
            "{{entreprise}}": lead.company_id.name or self.env.company.name,
        }
        body = str(self.body or "")
        for key, value in values.items():
            body = body.replace(key, str(escape(value)))
        return Markup(body)
