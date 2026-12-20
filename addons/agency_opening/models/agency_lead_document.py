from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class AgencyDocumentType(models.Model):
    """Pièces à demander au commercial (CRM > Configuration > Ouverture d'agence)."""

    _name = "agency.document.type"
    _description = "Pièce à fournir (paramétrage)"
    _order = "sequence, id"

    sequence = fields.Integer(default=10)
    name = fields.Char(string="Pièce", required=True)
    active = fields.Boolean(
        string="Demandée",
        default=True,
        help="Si cochée, la pièce est demandée au commercial à la confirmation de l'accord de principe.",
    )

    _name_unique = models.Constraint("UNIQUE(name)", "Cette pièce existe déjà.")


class AgencyLeadDocument(models.Model):
    _name = "agency.lead.document"
    _description = "Pièce justificative de demande d'agence"
    _order = "id"
    _inherit = ["mail.thread"]

    _REQUIRED_DOCUMENT_NAMES = (
        "Registre de Commerce (RC)",
        "Statuts de la société",
        "Copie CIN / Passeport du Gérant",
        "Contrat de bail commercial ou Titre de propriété",
        "Plan d'aménagement du local",
        "Attestation bancaire (RIB)",
    )
    _LEGACY_DOCUMENT_NAMES = {
        "Extrait du registre de commerce (RC)": "Registre de Commerce (RC)",
        "Statuts": "Statuts de la société",
        "CIN du gérant": "Copie CIN / Passeport du Gérant",
        "Contrat de bail": "Contrat de bail commercial ou Titre de propriété",
        "Plan du local": "Plan d'aménagement du local",
    }

    lead_id = fields.Many2one("crm.lead", required=True, ondelete="cascade", index=True)
    name = fields.Char(required=True, tracking=True)
    is_required = fields.Boolean(default=True, readonly=True)
    document_file = fields.Binary(attachment=True)
    file_name = fields.Char()
    state = fields.Selection(
        [
            ("a_fournir", "En attente du document"),
            ("recue", "Document reçu"),
            ("en_cours_controle", "En cours de contrôle"),
            ("non_conforme", "Non conforme"),
            ("a_completer", "En attente de remplacement"),
            ("validee", "Validée conforme"),
        ],
        required=True,
        default="a_fournir",
        tracking=True,
    )
    rejection_reason = fields.Text(string="Motif du rejet", tracking=True)
    history_ids = fields.One2many(
        "agency.lead.document.history",
        "document_id",
        string="Versions remplacées",
    )

    @api.model
    def _agency_required_document_names(self):
        """Pièces actives du paramétrage (dans l'ordre configuré)."""
        return tuple(self.env["agency.document.type"].sudo().search([]).mapped("name"))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get("agency_create_required_documents"):
            raise UserError(
                _("La checklist des pièces obligatoires est créée par le système.")
            )
        allowed_names = set(self._agency_required_document_names())
        requested = set()
        for vals in vals_list:
            name = vals.get("name")
            lead = self.env["crm.lead"].browse(vals.get("lead_id")).sudo()
            if name not in allowed_names:
                raise ValidationError(
                    _("Seules les pièces paramétrées et actives peuvent être ajoutées.")
                )
            if not lead.is_agency_opening or lead.agency_status not in ("documents", "adv", "start"):
                raise ValidationError(
                    _(
                        "Les pièces obligatoires ne peuvent être créées qu'après "
                        "la confirmation de l'accord de principe."
                    )
                )
            key = (lead.id, name)
            if key in requested or self.search_count(
                [("lead_id", "=", lead.id), ("name", "=", name)]
            ):
                raise ValidationError(
                    _("Cette pièce obligatoire existe déjà dans le dossier.")
                )
            requested.add(key)
            vals["is_required"] = True
        return super().create(vals_list)

    def _agency_normalize_legacy_names(self, lead):
        for document in lead.checklist_ids:
            target_name = self._LEGACY_DOCUMENT_NAMES.get(document.name)
            if target_name:
                document.sudo().write({"name": target_name})

    def write(self, vals):
        vals = dict(vals)
        if {"name", "lead_id", "is_required"} & vals.keys() and not self.env.su:
            raise UserError(
                _("Le nom et le caractère obligatoire des pièces ne peuvent pas être modifiés.")
            )
        if vals.get("is_required") is False:
            raise UserError(_("Une pièce obligatoire ne peut pas être rendue facultative."))
        is_upload = "document_file" in vals or "file_name" in vals
        is_commercial = self.env.user.has_group(
            "agency_opening.group_agency_commercial"
        )
        is_adv = self.env.user.has_group("agency_opening.group_agency_adv")
        if is_upload and not is_commercial:
            raise UserError(_("Seul le groupe Commercial peut déposer une pièce."))
        if is_upload and any(
            document.lead_id.is_agency_opening
            and document.lead_id.agency_status != "documents"
            and document.state not in ("non_conforme", "a_completer")
            for document in self
        ):
            raise UserError(
                _(
                    "Les pièces ne peuvent être déposées que lorsque le dossier les "
                    "demande ou attend un complément."
                )
            )
        if "state" in vals and not is_adv and not (
            is_commercial and is_upload and vals["state"] == "recue"
        ):
            raise UserError(_("Seul le Service ADV peut modifier l'état de contrôle."))
        if "rejection_reason" in vals and not is_adv and not is_upload:
            raise UserError(_("Seul le Service ADV peut modifier le motif de rejet."))
        if is_upload and not vals.get("document_file"):
            raise ValidationError(_("Le fichier déposé ne peut pas être vide."))

        for document in self:
            if is_upload and document.document_file:
                self.env["agency.lead.document.history"].sudo().create(
                    {
                        "document_id": document.id,
                        "name": document.name,
                        "document_file": document.document_file,
                        "file_name": document.file_name,
                        "replaced_by": self.env.user.id,
                    }
                )
        if is_upload:
            vals.update({"state": "recue", "rejection_reason": False})
        result = super().write(vals)
        if is_upload:
            self._agency_check_leads_received_documents()
        return result

    def action_start_control(self):
        self._require_adv()
        for document in self:
            if not document.document_file:
                raise UserError(_("Une pièce sans fichier ne peut pas être contrôlée."))
            document.write({"state": "en_cours_controle"})
        return True

    def action_validate_document(self):
        self._require_adv()
        for document in self:
            if not document.document_file:
                raise UserError(_("Une pièce sans fichier ne peut pas être validée."))
            document.write({"state": "validee", "rejection_reason": False})
        self.mapped("lead_id")._agency_check_validated_documents()
        return True

    def action_reject_document(self, reason):
        """B1 : l'ADV indique une pièce à corriger -> B2 retour en Pièces demandées."""
        self._require_adv()
        reason = (reason or "").strip()
        if not reason:
            raise ValidationError(_("Le motif du rejet est obligatoire."))
        for document in self:
            if not document.document_file:
                raise UserError(_("Une pièce sans fichier ne peut pas être rejetée."))
            document.write({"state": "non_conforme", "rejection_reason": reason})
        for lead in self.mapped("lead_id"):
            docs = self.filtered(lambda d: d.lead_id == lead)
            lead._agency_return_documents(
                "; ".join("%s : %s" % (d.name, reason) for d in docs)
            )
        return True

    def _agency_check_leads_received_documents(self):
        self.mapped("lead_id")._agency_check_received_documents()

    def unlink(self):
        if any(document.is_required for document in self):
            raise UserError(
                _(
                    "Action interdite : Les pièces administratives obligatoires "
                    "ne peuvent pas être supprimées du dossier."
                )
            )
        return super().unlink()

    def action_open_rejection_wizard(self):
        self._require_adv()
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Rejeter la pièce"),
            "res_model": "agency.document.reject.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_lead_id": self.lead_id.id,
                "default_document_id": self.id,
            },
        }

    def action_open_document_upload(self):
        if not self.env.user.has_group("agency_opening.group_agency_commercial"):
            raise UserError(_("Seul le groupe Commercial peut remplacer une pièce."))
        self.ensure_one()
        if self.state not in ("non_conforme", "a_completer"):
            raise UserError(
                _("Cette action est réservée au remplacement d'une pièce rejetée.")
            )
        return {
            "type": "ir.actions.act_window",
            "name": _("Remplacer le document"),
            "res_model": "agency.lead.document",
            "view_mode": "form",
            "view_id": self.env.ref(
                "agency_opening.view_agency_document_form"
            ).id,
            "res_id": self.id,
            "target": "new",
        }

    def _require_adv(self):
        if not self.env.user.has_group("agency_opening.group_agency_adv"):
            raise UserError(_("Cette action est réservée au Service ADV."))

    @api.constrains("state", "rejection_reason")
    def _check_rejection_reason(self):
        for document in self:
            if document.state == "non_conforme" and not document.rejection_reason:
                raise ValidationError(
                    _("Le motif est obligatoire pour une pièce non conforme.")
                )


class AgencyLeadDocumentHistory(models.Model):
    _name = "agency.lead.document.history"
    _description = "Historique des versions de pièce"
    _order = "replaced_on desc, id desc"

    document_id = fields.Many2one(
        "agency.lead.document",
        required=True,
        ondelete="cascade",
        index=True,
    )
    name = fields.Char(required=True)
    document_file = fields.Binary(attachment=True, required=True)
    file_name = fields.Char()
    replaced_on = fields.Datetime(required=True, default=fields.Datetime.now)
    replaced_by = fields.Many2one(
        "res.users",
        required=True,
        default=lambda self: self.env.user,
    )
