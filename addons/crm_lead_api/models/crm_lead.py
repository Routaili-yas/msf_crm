from odoo import fields, models


class CrmLead(models.Model):
    _inherit = "crm.lead"

    api_external_ref = fields.Char(
        string="Référence externe (API)", index=True, copy=False, readonly=True,
        help="Identifiant fourni par l'application qui a créé le lead via l'API.",
    )
    api_client = fields.Char(string="Créé par l'API", copy=False, readonly=True)
    api_source = fields.Char(string="Canal d'origine (API)", copy=False, readonly=True)
    api_source_url = fields.Char(string="Lien d'origine", copy=False, readonly=True)
    # Portail prospects : le formulaire est rempli par un CP pour le commerçant
    referral_agent_name = fields.Char(string="Nom du CP", tracking=True)
    referral_agent_code = fields.Char(string="Matricule CP", tracking=True)
    referral_agent_branch = fields.Char(string="Agence Arrawaj", tracking=True)
    referral_region = fields.Char(string="Région (déclarée)", tracking=True)
    business_activity = fields.Char(string="Activité du commerçant", tracking=True)

    _api_external_ref_unique = models.Constraint(
        "UNIQUE(api_client, api_external_ref)",
        "Cette référence externe existe déjà pour ce client API.",
    )
