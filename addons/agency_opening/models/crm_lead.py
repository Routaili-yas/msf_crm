"""Pipeline « Ouverture d'agence » - processus YAFRO (UC-CRM-01).

E1 Nouveau lead -> E2 Qualification -> E3 Qualifié (ou Non qualifié)
-> E4 Comité de validation -> E5 Accord de principe -> E6 Pièces demandées
-> E7 Contrôle ADV -> E8 Démarrage

Règles de gestion :
  RG1 Affectation Sales en tour de rôle (round-robin) à la création.
  RG2 Ouverture du lead par le Sales affecté = passage auto en Qualification.
  RG3 Affectation du commercial selon région -> zone -> ville.
  RG4 2 validations du comité = passage auto en Accord de principe.
  RG5 Démarrage uniquement si toutes les pièces sont validées.

Les changements d'étape se font uniquement par les boutons / automatismes
(contexte ``agency_workflow``) : le glisser-déposer est bloqué.
"""

import base64

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .agency_contract_pdf import render_moral_contract, render_physical_contract

COMMITTEE_VALIDATIONS_REQUIRED = 2
ROUND_ROBIN_PARAM = "agency_opening.sales_round_robin_last_user_id"
# Étapes du commercial où il peut renseigner / corriger le type de personne
PERSON_TYPE_EDITABLE_STATUSES = ("qualified", "documents")

GROUP_ESALES = "agency_opening.group_agency_esales"
GROUP_COMMERCIAL = "agency_opening.group_agency_commercial"
GROUP_COMMITTEE = "agency_opening.group_agency_committee"
GROUP_DIRECTION = "agency_opening.group_agency_direction"
GROUP_ADV = "agency_opening.group_agency_adv"

# xmlid de l'étape -> valeur de agency_status
STAGE_STATUS = {
    "stage_agency_new": "new",
    "stage_agency_to_qualify": "qualification",
    "stage_agency_qualified": "qualified",
    "stage_agency_non_qualified": "non_qualified",
    "stage_agency_committee": "committee",
    "stage_agency_principle": "principle",
    "stage_agency_documents": "documents",
    "stage_agency_adv": "adv",
    "stage_agency_active": "start",
}


class CrmLead(models.Model):
    _inherit = "crm.lead"

    is_agency_opening = fields.Boolean(
        string="Demande d'ouverture d'agence / franchise",
        tracking=True,
    )
    agency_status = fields.Selection(
        [
            ("new", "Nouveau lead"),
            ("qualification", "Qualification"),
            ("qualified", "Qualifié"),
            ("non_qualified", "Non qualifié"),
            ("committee", "Comité de validation"),
            ("principle", "Accord de principe"),
            ("documents", "Pièces demandées"),
            ("adv", "Contrôle ADV"),
            ("start", "Démarrage"),
        ],
        string="Étape du dossier",
        default="new",
        tracking=True,
        copy=False,
        readonly=True,
    )

    # E1-E3 : affectations (RG1, RG3)
    agency_sales_id = fields.Many2one(
        "res.users", string="Sales affecté", tracking=True, copy=False, readonly=True
    )
    agency_commercial_id = fields.Many2one(
        "res.users", string="Commercial", tracking=True, copy=False, readonly=True
    )
    agency_region_id = fields.Many2one("agency.region", string="Région", tracking=True)
    agency_zone_id = fields.Many2one(
        "agency.zone",
        string="Zone (ZT)",
        tracking=True,
        domain="[('region_id', '=?', agency_region_id)]",
    )
    agency_city_id = fields.Many2one(
        "agency.city",
        string="Ville (secteur)",
        tracking=True,
        domain="[('zone_id', '=?', agency_zone_id)]",
    )
    non_qualification_reason = fields.Text(string="Motif de non-qualification", readonly=True, copy=False)

    # Onglet Contacts : coordonnées du local et identité du porteur
    premises_latitude = fields.Float(string="Latitude du local", digits=(10, 7), tracking=True)
    premises_longitude = fields.Float(string="Longitude du local", digits=(10, 7), tracking=True)
    premises_map_url = fields.Char(string="Carte", compute="_compute_premises_map_url")
    company_owner = fields.Char(string="Propriétaire", tracking=True)
    company_legal_type = fields.Selection(
        [
            ("sarl", "S.A.R.L"),
            ("sarlau", "S.A.R.L AU"),
            ("sa", "S.A"),
            ("snc", "S.N.C"),
            ("physique", "Personne physique"),
            ("auto", "Auto-entrepreneur"),
        ],
        string="Type de société",
        tracking=True,
    )
    company_patente = fields.Char(string="Patente", tracking=True)
    company_capital = fields.Monetary(string="Capital", currency_field="company_currency", tracking=True)
    company_rc_court = fields.Char(string="Registre de commerce de", tracking=True)
    company_rc_number = fields.Char(string="N° RC", tracking=True)
    company_if = fields.Char(string="Identifiant fiscal (IF)", tracking=True)
    company_ice = fields.Char(string="ICE", tracking=True)
    contact_cin = fields.Char(string="N° CIN", tracking=True)
    contact_cin_file = fields.Binary(string="PJ CIN", attachment=True, copy=False)
    contact_cin_filename = fields.Char(string="Nom du fichier CIN", copy=False)
    contact_education_level = fields.Selection(
        [
            ("none", "Sans diplôme"),
            ("primary", "Primaire"),
            ("middle", "Collège"),
            ("high", "Lycée (sans bac)"),
            ("bac", "Bac"),
            ("bac2", "Bac+2 (DTS, DUT, BTS)"),
            ("bac3", "Bac+3 (Licence)"),
            ("bac4", "Bac+4"),
            ("bac5", "Bac+5 (Master, Ingénieur)"),
            ("doctorate", "Doctorat"),
        ],
        string="Niveau d'étude",
        tracking=True,
    )

    # E2 : appréciation du Sales (remplie uniquement par l'équipe E-Sales)
    sales_observation = fields.Selection(
        [
            ("interested", "Intéressé"),
            ("moderately", "Moyennement intéressé"),
            ("info_only", "Demande juste des informations"),
            ("more_info", "Des renseignements complémentaires"),
            ("unreachable", "Injoignable"),
        ],
        string="Observation",
        tracking=True,
    )
    sales_has_premises = fields.Selection(
        [("yes", "Oui"), ("no", "Non")],
        string="Local",
        tracking=True,
    )
    # E3 : renseigné par le commercial lors de la visite (obligatoire pour soumettre au comité)
    sales_person_type = fields.Selection(
        [("physique", "Personne physique"), ("morale", "Personne morale")],
        string="Type de personne",
        tracking=True,
    )

    # E3 : informations du commercial
    premises_photo_ids = fields.Many2many(
        "ir.attachment",
        "crm_lead_agency_photo_rel",
        "lead_id",
        "attachment_id",
        string="Photos du local",
        copy=False,
    )
    visit_date = fields.Date(string="Date de la visite", copy=False)
    visit_report = fields.Html(string="Compte rendu de visite", copy=False)

    # E4 : comité de validation (RG4)
    committee_vote_ids = fields.One2many(
        "agency.committee.vote", "lead_id", string="Visas du comité", copy=False
    )
    committee_validation_count = fields.Integer(
        string="Validations du comité",
        compute="_compute_committee_validation_count",
        store=True,
    )
    committee_user_has_voted = fields.Boolean(compute="_compute_committee_user_has_voted")

    # E5 : accord de principe
    principle_date = fields.Datetime(string="Date de l'accord de principe", readonly=True, copy=False)
    principle_attachment_id = fields.Many2one(
        "ir.attachment", string="Document accord de principe", readonly=True, copy=False
    )
    contract_attachment_id = fields.Many2one(
        "ir.attachment", string="Contrat", readonly=True, copy=False
    )
    principle_confirmed_by = fields.Many2one("res.users", string="Accord confirmé par", readonly=True, copy=False)
    principle_confirmed_date = fields.Datetime(string="Date de confirmation", readonly=True, copy=False)

    # E6-E7 : pièces
    checklist_ids = fields.One2many("agency.lead.document", "lead_id", string="Checklist des pièces")
    all_documents_valid = fields.Boolean(
        string="Toutes les pièces sont validées",
        compute="_compute_all_documents_valid",
        store=True,
    )

    # ------------------------------------------------------------------
    # Calculs
    # ------------------------------------------------------------------
    @api.depends("committee_vote_ids.decision")
    def _compute_committee_validation_count(self):
        for lead in self:
            lead.committee_validation_count = len(
                lead.committee_vote_ids.filtered(lambda v: v.decision == "validate")
            )

    @api.depends_context("uid")
    @api.depends("committee_vote_ids.user_id")
    def _compute_committee_user_has_voted(self):
        for lead in self:
            lead.committee_user_has_voted = self.env.user in lead.committee_vote_ids.user_id

    @api.depends("premises_latitude", "premises_longitude")
    def _compute_premises_map_url(self):
        for lead in self:
            if lead.premises_latitude or lead.premises_longitude:
                lead.premises_map_url = "https://www.google.com/maps?q=%s,%s" % (
                    lead.premises_latitude, lead.premises_longitude
                )
            else:
                lead.premises_map_url = False

    @api.constrains("company_ice")
    def _check_company_ice(self):
        for lead in self:
            ice = (lead.company_ice or "").replace(" ", "")
            if ice and not (ice.isdigit() and len(ice) == 15):
                raise UserError(_("L'ICE doit comporter exactement 15 chiffres."))

    @api.constrains("premises_latitude", "premises_longitude")
    def _check_premises_gps(self):
        for lead in self:
            if not -90 <= lead.premises_latitude <= 90 or not -180 <= lead.premises_longitude <= 180:
                raise UserError(_("Coordonnées GPS invalides (latitude -90 à 90, longitude -180 à 180)."))

    @api.depends("checklist_ids.state", "checklist_ids.document_file")
    def _compute_all_documents_valid(self):
        for lead in self:
            lead.all_documents_valid = bool(lead.checklist_ids) and all(
                doc.state == "validee" and doc.document_file for doc in lead.checklist_ids
            )

    @api.onchange("agency_city_id")
    def _onchange_agency_city_id(self):
        if self.agency_city_id:
            self.agency_zone_id = self.agency_city_id.zone_id
            self.agency_region_id = self.agency_city_id.region_id

    @api.onchange("agency_zone_id")
    def _onchange_agency_zone_id(self):
        if self.agency_zone_id:
            self.agency_region_id = self.agency_zone_id.region_id
            if self.agency_city_id and self.agency_city_id.zone_id != self.agency_zone_id:
                self.agency_city_id = False

    # ------------------------------------------------------------------
    # Outils
    # ------------------------------------------------------------------
    def _agency_stage(self, xmlid):
        stage = self.env.ref(f"agency_opening.{xmlid}", raise_if_not_found=False)
        if not stage:
            raise UserError(_("L'étape de pipeline requise n'est pas installée."))
        return stage

    def _agency_stage_xmlid(self, stage):
        for xmlid in STAGE_STATUS:
            if stage and stage == self._agency_stage(xmlid):
                return xmlid
        return False

    def _agency_require_group(self, *xmlids):
        if not any(self.env.user.has_group(x) for x in xmlids):
            raise UserError(_("Vous n'êtes pas autorisé à effectuer cette action."))

    def _agency_check_status(self, *statuses):
        for lead in self:
            if not lead.is_agency_opening or lead.agency_status not in statuses:
                raise UserError(
                    _("Action impossible à l'étape « %s ».")
                    % dict(self._fields["agency_status"].selection).get(lead.agency_status, "")
                )

    def _agency_move(self, xmlid, extra_vals=None):
        """Change d'étape (seul chemin autorisé) en synchronisant agency_status."""
        vals = {
            "stage_id": self._agency_stage(xmlid).id,
            "agency_status": STAGE_STATUS[xmlid],
            **(extra_vals or {}),
        }
        self.sudo().with_context(agency_workflow=True, mail_auto_subscribe_no_notify=True).write(vals)

    def _agency_link(self):
        self.ensure_one()
        base_url = self.get_base_url()
        return "%s/mail/view?model=crm.lead&res_id=%s" % (base_url, self.id)

    def _agency_notify(self, body, group_xmlids=(), user_ids=None, subject=None):
        """Notifie (boîte de réception Odoo + email selon les préférences) et trace dans le chatter."""
        partners = self.env["res.partner"]
        if user_ids:
            partners |= self.env["res.users"].browse(user_ids).partner_id
        group_names = []
        for group_xmlid in group_xmlids:
            group = self.env.ref(group_xmlid, raise_if_not_found=False)
            if group:
                partners |= group.user_ids.filtered("active").partner_id
                group_names.append(group.name)
        for lead in self:
            message = Markup("%s") % body
            message += Markup('<br/><a href="%s">Ouvrir le dossier</a>') % lead._agency_link()
            if group_names:
                message += Markup("<br/><b>%s</b> %s") % (_("Destinataires :"), ", ".join(group_names))
            lead.sudo().message_post(
                body=message,
                subject=subject,
                partner_ids=partners.ids,
                message_type="comment",
                subtype_xmlid="mail.mt_note",
            )

    # ------------------------------------------------------------------
    # Création / écriture
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        new_stage = self.env.ref("agency_opening.stage_agency_new", raise_if_not_found=False)
        for vals in vals_list:
            if vals.get("is_agency_opening") and new_stage:
                vals["stage_id"] = new_stage.id
                vals["agency_status"] = "new"
        leads = super().create(vals_list)
        leads.filtered("is_agency_opening")._agency_assign_sales_round_robin()
        return leads

    def write(self, vals):
        if (
            "stage_id" in vals
            and not self.env.context.get("agency_workflow")
            and any(lead.is_agency_opening for lead in self)
        ):
            raise UserError(
                _(
                    "Les étapes d'un dossier d'ouverture d'agence avancent uniquement "
                    "via les boutons du dossier (processus YAFRO)."
                )
            )
        if "is_agency_opening" in vals and not vals["is_agency_opening"] and any(
            lead.is_agency_opening for lead in self
        ):
            raise UserError(_("Un dossier d'agence ne peut pas être retiré de son workflow."))
        if (
            {"sales_observation", "sales_has_premises"} & set(vals)
            and not self.env.su
            and not self.env.user.has_group(GROUP_ESALES)
            and not self.env.user.has_group("base.group_system")
        ):
            raise UserError(_("Les champs « Observation » et « Local » sont réservés à l'équipe E-Sales."))
        person_type_changed = self.browse()
        if "sales_person_type" in vals:
            if not self.env.su and not self.env.user.has_group("base.group_system"):
                if not self.env.user.has_group(GROUP_COMMERCIAL):
                    raise UserError(_("Le champ « Type de personne » est renseigné par le commercial."))
                if any(
                    lead.is_agency_opening and lead.agency_status not in PERSON_TYPE_EDITABLE_STATUSES
                    for lead in self
                ):
                    raise UserError(
                        _(
                            "Le type de personne se modifie aux étapes du commercial : "
                            "Qualifié et Pièces demandées."
                        )
                    )
            person_type_changed = self.filtered(
                lambda lead: lead.sales_person_type != vals["sales_person_type"]
            )
        becoming_agency = (
            self.filtered(lambda lead: not lead.is_agency_opening)
            if vals.get("is_agency_opening")
            else self.browse()
        )
        result = super().write(vals)
        if becoming_agency:
            becoming_agency._agency_move("stage_agency_new")
            becoming_agency._agency_assign_sales_round_robin()
        # Le contrat (physique / morale) et l'accord dépendent du type de personne :
        # on les régénère s'ils existent déjà.
        for lead in person_type_changed.filtered("contract_attachment_id"):
            lead._agency_generate_principle_document()
            lead._agency_generate_contract_document()
        return result

    # ------------------------------------------------------------------
    # E1 -> E2 : RG1 affectation Sales en tour de rôle, RG2 ouverture
    # ------------------------------------------------------------------
    def _agency_next_sales_user(self):
        group = self.env.ref(GROUP_ESALES)
        sales = group.user_ids.filtered(lambda u: u.active and not u.share).sorted("id")
        if not sales:
            return self.env["res.users"]
        params = self.env["ir.config_parameter"].sudo()
        last_id = int(params.get_param(ROUND_ROBIN_PARAM, 0) or 0)
        following = sales.filtered(lambda u: u.id > last_id)
        user = following[:1] or sales[:1]
        params.set_param(ROUND_ROBIN_PARAM, user.id)
        return user

    def _agency_assign_sales_round_robin(self):
        for lead in self:
            user = lead._agency_next_sales_user()
            if not user:
                lead._agency_notify(
                    _("Aucun membre actif dans le groupe E-Sales : lead non affecté."),
                    group_xmlids=(GROUP_DIRECTION,),
                )
                continue
            lead.sudo().with_context(mail_auto_subscribe_no_notify=True).write(
                {"user_id": user.id, "agency_sales_id": user.id}
            )
            lead._agency_notify(
                _("Vous avez un lead affecté : « %s ».") % lead.name,
                user_ids=[user.id],
                subject=_("Vous avez un lead affecté"),
            )

    def web_read(self, specification):
        # RG2 : l'ouverture du lead par le Sales affecté le passe en Qualification.
        if len(self) == 1 and self.is_agency_opening and self.agency_status == "new":
            if self.env.user == self.agency_sales_id:
                self._agency_move("stage_agency_to_qualify")
                self.invalidate_recordset()
        return super().web_read(specification)

    # ------------------------------------------------------------------
    # E2 -> E3 : qualification (Sales), RG3 affectation du commercial
    # ------------------------------------------------------------------
    def action_agency_qualify_ok(self):
        self._agency_require_group(GROUP_ESALES)
        self._agency_check_status("qualification")
        for lead in self:
            if not lead.agency_region_id:
                raise UserError(
                    _("Renseignez au moins la région (et si possible la zone et la ville) avant de qualifier.")
                )
            commercial = self.env["agency.commercial.rule"].sudo()._find_commercial(
                lead.agency_region_id, lead.agency_zone_id, lead.agency_city_id
            )
            if not commercial:
                raise UserError(
                    _(
                        "Aucun commercial n'est paramétré pour %s. Ajoutez une règle dans "
                        "CRM > Configuration > Affectation des commerciaux."
                    )
                    % " / ".join(
                        filter(None, [lead.agency_region_id.name, lead.agency_zone_id.name, lead.agency_city_id.name])
                    )
                )
            lead._agency_move(
                "stage_agency_qualified",
                {"agency_commercial_id": commercial.id, "user_id": commercial.id},
            )
            lead._agency_notify(
                _("Le lead « %s » est qualifié et vous a été affecté. Complétez les informations, "
                  "ajoutez les photos du local et le compte rendu de visite.") % lead.name,
                user_ids=[commercial.id],
                subject=_("Vous avez un lead affecté"),
            )
        return True

    def action_agency_open_non_qualify_wizard(self):
        self._agency_require_group(GROUP_ESALES)
        self._agency_check_status("qualification")
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Qualifier KO : lead non qualifié"),
            "res_model": "agency.lead.refusal.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_lead_id": self.id, "default_action": "non_qualify"},
        }

    def _agency_non_qualify(self, reason):
        self._agency_require_group(GROUP_ESALES)
        self._agency_check_status("qualification")
        for lead in self:
            lead._agency_move("stage_agency_non_qualified", {"non_qualification_reason": reason})
            lead._agency_notify(_("Lead non qualifié. Motif : %s") % reason)

    # ------------------------------------------------------------------
    # E3 -> E4 : soumission au comité (Commercial)
    # ------------------------------------------------------------------
    def action_agency_submit_committee(self):
        self._agency_require_group(GROUP_COMMERCIAL)
        self._agency_check_status("qualified")
        for lead in self:
            missing = []
            if not lead.premises_photo_ids:
                missing.append(_("photos du local"))
            if not (lead.visit_report and escape(lead.visit_report).striptags().strip()):
                missing.append(_("compte rendu de visite"))
            if not lead.sales_person_type:
                missing.append(_("type de personne (physique / morale)"))
            if missing:
                raise UserError(_("Avant de soumettre au comité, ajoutez : %s.") % ", ".join(missing))
            lead._agency_move("stage_agency_committee")
            lead._agency_notify(
                _("Le dossier « %s » attend la validation du comité (%s validations requises).")
                % (lead.name, COMMITTEE_VALIDATIONS_REQUIRED),
                group_xmlids=(GROUP_COMMITTEE,),
                subject=_("Dossier à valider par le comité"),
            )
        return True

    # ------------------------------------------------------------------
    # E4 -> E5 : comité (RG4) et accord de principe
    # ------------------------------------------------------------------
    def _agency_committee_vote(self, decision, comment=False):
        self._agency_require_group(GROUP_COMMITTEE)
        self._agency_check_status("committee")
        for lead in self:
            if self.env.user in lead.committee_vote_ids.user_id:
                raise UserError(_("Vous vous êtes déjà prononcé sur ce dossier."))
            self.env["agency.committee.vote"].sudo().create(
                {"lead_id": lead.id, "user_id": self.env.user.id, "decision": decision, "comment": comment}
            )
            if decision == "validate":
                lead._agency_notify(
                    _("Validation du comité par %(user)s (%(count)s/%(required)s).")
                    % {
                        "user": self.env.user.name,
                        "count": lead.committee_validation_count,
                        "required": COMMITTEE_VALIDATIONS_REQUIRED,
                    }
                )
                if lead.committee_validation_count >= COMMITTEE_VALIDATIONS_REQUIRED:
                    lead._agency_reach_principle()
            else:
                lead._agency_notify(
                    _("Refus du comité par %(user)s. Motif : %(reason)s")
                    % {"user": self.env.user.name, "reason": comment}
                )

    def action_agency_committee_validate(self):
        self._agency_committee_vote("validate")
        return True

    def action_agency_open_committee_refuse_wizard(self):
        self._agency_require_group(GROUP_COMMITTEE)
        self._agency_check_status("committee")
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Refuser le dossier"),
            "res_model": "agency.lead.refusal.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_lead_id": self.id, "default_action": "committee_refuse"},
        }

    def _agency_reach_principle(self):
        for lead in self:
            lead._agency_move("stage_agency_principle", {"principle_date": fields.Datetime.now()})
            attachment = lead._agency_generate_principle_document()
            attachment |= lead._agency_generate_contract_document()
            lead._agency_notify(
                _("Le comité a validé le dossier : l'accord de principe et le contrat sont générés. "
                  "L'accord doit être confirmé."),
                group_xmlids=(GROUP_COMMITTEE,),
                user_ids=lead.agency_commercial_id.ids,
                subject=_("Accord de principe généré"),
            )
            if attachment:
                lead.sudo().message_post(
                    body=_("Documents générés : accord de principe et contrat."),
                    attachment_ids=attachment.ids,
                    message_type="comment",
                    subtype_xmlid="mail.mt_note",
                )

    def _agency_render_document(self, report_xmlid, title, field_name, pdf=None):
        self.ensure_one()
        if pdf is None:
            report = self.env.ref(report_xmlid).sudo()
            pdf, _fmt = report._render_qweb_pdf(report.report_name, res_ids=self.ids)
        old = self[field_name]
        attachment = self.env["ir.attachment"].sudo().create({
            "name": "%s - %s.pdf" % (title, self.contact_name or self.partner_name or self.name),
            "type": "binary",
            "datas": base64.b64encode(pdf),
            "mimetype": "application/pdf",
            "res_model": "crm.lead",
            "res_id": self.id,
        })
        self.sudo().with_context(agency_workflow=True).write({field_name: attachment.id})
        if old:
            old.sudo().unlink()
        return attachment

    def _agency_generate_principle_document(self):
        return self._agency_render_document(
            "agency_opening.action_report_accord_principe", _("Accord de principe"), "principle_attachment_id"
        )

    def _agency_is_physical_person(self):
        """Type de personne (commercial, visite) ; à défaut, personne physique sauf société (SARL, SA, SNC...)."""
        self.ensure_one()
        if self.sales_person_type:
            return self.sales_person_type == "physique"
        return self.company_legal_type not in ("sarl", "sarlau", "sa", "snc")

    def _agency_physical_contract_values(self):
        self.ensure_one()
        address = ", ".join(filter(None, [
            " ".join(filter(None, [self.street, self.street2])),
            " ".join(filter(None, [self.zip, self.agency_city_id.name or self.city])),
        ]))
        return {
            "name": self.contact_name or "",
            "cin": self.contact_cin or "",
            "rc_court": self.company_rc_court or "",
            "rc_number": self.company_rc_number or "",
            "address": address,
        }

    def _agency_moral_contract_values(self):
        self.ensure_one()
        capital = ""
        if self.company_capital:
            capital = "{:,.0f}".format(self.company_capital).replace(",", " ")
        street = " ".join(filter(None, [self.street, self.street2]))
        city = " ".join(filter(None, [self.zip, self.agency_city_id.name or self.city]))
        return {
            "company": self.partner_name or "",
            "capital": capital,
            "address1": street or city,
            "address2": city if street else "",
            "address": ", ".join(filter(None, [street, city])),
            "rc_court": self.company_rc_court or "",
            "rc_number": self.company_rc_number or "",
            "name": self.contact_name or "",
            "cin": self.contact_cin or "",
        }

    def _agency_generate_contract_document(self):
        if self._agency_is_physical_person():
            pdf = render_physical_contract(self._agency_physical_contract_values())
        else:
            pdf = render_moral_contract(self._agency_moral_contract_values())
        return self._agency_render_document(None, _("Contrat"), "contract_attachment_id", pdf=pdf)

    def _agency_contract_body(self):
        self.ensure_one()
        template = self.env.ref("agency_opening.document_template_contract", raise_if_not_found=False)
        return template.sudo()._render_for_lead(self) if template else ""

    def action_agency_open_documents(self):
        """Bouton intelligent : télécharger l'accord de principe et le contrat."""
        self.ensure_one()
        self._agency_require_group(GROUP_COMMERCIAL, GROUP_COMMITTEE, GROUP_DIRECTION, GROUP_ADV)
        self._agency_check_status("principle", "documents", "adv", "start")
        if not self.principle_attachment_id:
            self._agency_generate_principle_document()
        if not self.contract_attachment_id:
            self._agency_generate_contract_document()
        return {
            "type": "ir.actions.act_window",
            "name": _("Accord de principe et contrat"),
            "res_model": "agency.lead.documents.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_lead_id": self.id},
        }

    def action_agency_regenerate_documents(self):
        """Régénère les 2 documents (ex. après correction des informations ou du modèle)."""
        self._agency_require_group(GROUP_COMMITTEE, GROUP_DIRECTION, GROUP_COMMERCIAL)
        self._agency_check_status("principle", "documents", "adv", "start")
        for lead in self:
            lead._agency_generate_principle_document()
            lead._agency_generate_contract_document()
        return True

    # ------------------------------------------------------------------
    # E5 -> E6 : confirmation de l'accord, réaffectation au commercial
    # ------------------------------------------------------------------
    def action_agency_confirm_principle(self):
        self._agency_require_group(GROUP_COMMITTEE)
        self._agency_check_status("principle")
        for lead in self:
            lead._agency_move(
                "stage_agency_documents",
                {
                    "principle_confirmed_by": self.env.user.id,
                    "principle_confirmed_date": fields.Datetime.now(),
                    "user_id": lead.agency_commercial_id.id or lead.user_id.id,
                },
            )
            lead._agency_ensure_required_documents()
            lead._agency_notify(
                _("L'accord de principe est confirmé. Remplissez les pièces demandées."),
                user_ids=lead.agency_commercial_id.ids,
                subject=_("Pièces demandées"),
            )
        return True

    def _agency_ensure_required_documents(self):
        self.ensure_one()
        Document = self.env["agency.lead.document"].sudo()
        existing = set(self.checklist_ids.mapped("name"))
        required = Document._agency_required_document_names()
        if not required:
            raise UserError(
                _(
                    "Aucune pièce n'est active : activez au moins une pièce dans "
                    "CRM > Configuration > Ouverture d'agence > Pièces à fournir."
                )
            )
        missing = [n for n in required if n not in existing]
        if missing:
            Document.with_context(agency_create_required_documents=True).create(
                [{"lead_id": self.id, "name": n, "is_required": True} for n in missing]
            )

    # ------------------------------------------------------------------
    # E6 <-> E7 : pièces, contrôle ADV, RG5 démarrage
    # ------------------------------------------------------------------
    def _agency_check_received_documents(self):
        """16 / B3 : pièces remplies (et aucune en attente de correction) -> Contrôle ADV."""
        for lead in self:
            docs = lead.checklist_ids.filtered("is_required")
            if (
                lead.is_agency_opening
                and lead.agency_status == "documents"
                and docs
                and all(d.document_file for d in docs)
                and not docs.filtered(lambda d: d.state in ("non_conforme", "a_completer"))
            ):
                lead._agency_move("stage_agency_adv")
                lead._agency_notify(
                    _("Les pièces du dossier « %s » sont prêtes pour le contrôle ADV.") % lead.name,
                    group_xmlids=(GROUP_ADV,),
                    subject=_("Dossier à contrôler"),
                )

    def _agency_check_validated_documents(self):
        """18 / RG5 : toutes les pièces validées -> Démarrage."""
        for lead in self:
            if lead.is_agency_opening and lead.agency_status == "adv" and lead.all_documents_valid:
                lead._agency_move("stage_agency_active")
                lead._agency_notify(
                    _("Toutes les pièces sont validées : le dossier « %s » passe en Démarrage.") % lead.name,
                    group_xmlids=(GROUP_DIRECTION, GROUP_ADV),
                    user_ids=lead.agency_commercial_id.ids,
                    subject=_("Dossier en Démarrage"),
                )

    def _agency_return_documents(self, reason):
        """B1 / B2 : retour en Pièces demandées, affecté au commercial."""
        for lead in self:
            if lead.agency_status == "adv":
                lead._agency_move(
                    "stage_agency_documents",
                    {"user_id": lead.agency_commercial_id.id or lead.user_id.id},
                )
            lead._agency_notify(
                _("Pièces à corriger ou compléter : %s") % reason,
                user_ids=lead.agency_commercial_id.ids or lead.user_id.ids,
                subject=_("Pièces à corriger"),
            )

    def action_agency_open_return_wizard(self):
        self._agency_require_group(GROUP_ADV)
        self._agency_check_status("adv")
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Retourner des pièces à corriger"),
            "res_model": "agency.document.reject.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_lead_id": self.id},
        }
