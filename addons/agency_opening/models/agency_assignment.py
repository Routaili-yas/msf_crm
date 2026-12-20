from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class AgencyRegion(models.Model):
    _name = "agency.region"
    _description = "Région"
    _order = "sequence, name"

    name = fields.Char(string="Région", required=True, translate=False)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    zone_ids = fields.One2many("agency.zone", "region_id", string="Zones")

    _name_unique = models.Constraint("UNIQUE(name)", "Cette région existe déjà.")


class AgencyZone(models.Model):
    _name = "agency.zone"
    _description = "Zone territoriale (ZT)"
    _order = "region_id, name"

    name = fields.Char(string="Zone (ZT)", required=True)
    region_id = fields.Many2one("agency.region", string="Région", required=True, ondelete="restrict")
    active = fields.Boolean(default=True)
    city_ids = fields.One2many("agency.city", "zone_id", string="Villes")

    _name_region_unique = models.Constraint(
        "UNIQUE(name, region_id)", "Cette zone existe déjà dans la région."
    )


class AgencyCity(models.Model):
    _name = "agency.city"
    _description = "Ville"
    _order = "name"

    name = fields.Char(string="Ville", required=True)
    zone_id = fields.Many2one("agency.zone", string="Zone (ZT)", required=True, ondelete="restrict")
    region_id = fields.Many2one(related="zone_id.region_id", store=True, string="Région")
    active = fields.Boolean(default=True)

    _name_zone_unique = models.Constraint(
        "UNIQUE(name, zone_id)", "Cette ville existe déjà dans la zone."
    )


class AgencyCommercialRule(models.Model):
    """RG3 : affectation du commercial selon région -> zone -> ville.

    La règle la plus précise l'emporte : ville, puis zone, puis région.
    """

    _name = "agency.commercial.rule"
    _description = "Règle d'affectation des commerciaux"
    _order = "region_id, zone_id, city_id"

    region_id = fields.Many2one("agency.region", string="Région", required=True, ondelete="cascade")
    zone_id = fields.Many2one(
        "agency.zone",
        string="Zone (ZT)",
        ondelete="cascade",
        domain="[('region_id', '=', region_id)]",
        help="Laisser vide pour couvrir toute la région.",
    )
    city_id = fields.Many2one(
        "agency.city",
        string="Ville",
        ondelete="cascade",
        domain="[('zone_id', '=', zone_id)]",
        help="Laisser vide pour couvrir toute la zone.",
    )
    user_id = fields.Many2one(
        "res.users",
        string="Commercial",
        required=True,
        domain=lambda self: [("group_ids", "in", self.env.ref("agency_opening.group_agency_commercial").id)],
    )
    active = fields.Boolean(default=True)

    _scope_unique = models.Constraint(
        "UNIQUE NULLS NOT DISTINCT(region_id, zone_id, city_id)",
        "Une règle existe déjà pour ce périmètre.",
    )

    @api.onchange("region_id")
    def _onchange_region_id(self):
        if self.zone_id and self.zone_id.region_id != self.region_id:
            self.zone_id = False

    @api.onchange("zone_id")
    def _onchange_zone_id(self):
        if self.city_id and self.city_id.zone_id != self.zone_id:
            self.city_id = False

    @api.constrains("region_id", "zone_id", "city_id")
    def _check_scope(self):
        for rule in self:
            if rule.city_id and not rule.zone_id:
                raise ValidationError(_("Indiquez la zone de la ville."))
            if rule.zone_id and rule.zone_id.region_id != rule.region_id:
                raise ValidationError(_("La zone n'appartient pas à la région choisie."))
            if rule.city_id and rule.city_id.zone_id != rule.zone_id:
                raise ValidationError(_("La ville n'appartient pas à la zone choisie."))

    @api.model
    def _find_commercial(self, region, zone, city):
        """Retourne le commercial de la règle la plus précise, ou un recordset vide."""
        candidates = []
        if city:
            candidates.append([("city_id", "=", city.id)])
        if zone:
            candidates.append([("zone_id", "=", zone.id), ("city_id", "=", False)])
        if region:
            candidates.append(
                [("region_id", "=", region.id), ("zone_id", "=", False), ("city_id", "=", False)]
            )
        for domain in candidates:
            rule = self.search(domain, limit=1)
            if rule:
                return rule.user_id
        return self.env["res.users"]


class AgencyCommitteeVote(models.Model):
    _name = "agency.committee.vote"
    _description = "Visa d'un membre du comité de validation"
    _order = "vote_date, id"

    lead_id = fields.Many2one("crm.lead", required=True, ondelete="cascade", index=True)
    user_id = fields.Many2one("res.users", string="Membre du comité", required=True, readonly=True)
    decision = fields.Selection(
        [("validate", "Validé"), ("refuse", "Refusé")],
        string="Décision",
        required=True,
        readonly=True,
    )
    comment = fields.Text(string="Commentaire / motif", readonly=True)
    vote_date = fields.Datetime(string="Date", default=fields.Datetime.now, readonly=True)

    _user_lead_unique = models.Constraint(
        "UNIQUE(lead_id, user_id)",
        "Chaque membre du comité ne peut se prononcer qu'une seule fois par dossier.",
    )
