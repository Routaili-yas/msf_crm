"""Réception d'un formulaire de contact externe -> crm.lead.

    POST /crm_web_form/lead      (multipart/form-data)

Champs attendus : last_name*, first_name*, email*, phone*, company_name*,
job_title*, website*, city*, service*, message*, consent*, attachment (fichier).

    GET /crm_web_form/cities   -> {"cities": [...]} (autocomplétion de la ville)

Réponses JSON :
    201 {"ok": true, "reference": <id>}
    400 {"ok": false, "errors": {"<champ>": "<message>"}}
    403 {"ok": false, "errors": {"_form": "Origine non autorisée."}}
    429 {"ok": false, "errors": {"_form": "Trop de demandes envoyées..."}}  (5 envois / 10 min par IP)

Paramètre système optionnel ``crm_web_form.allowed_origins`` : origines
autorisées séparées par des virgules (ex. ``https://www.cashplus.ma``).
Vide = toutes les origines sont acceptées.
"""

import base64
import logging
import re
import threading
import time
from collections import defaultdict, deque

from markupsafe import Markup, escape

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 Mo
ALLOWED_TYPES = {
    "application/pdf",
    "image/jpeg",
    "image/png",
    "image/webp",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
# Limite d'envois par adresse IP (par processus Odoo) : 5 demandes / 10 minutes.
RATE_LIMIT = 5
RATE_WINDOW = 600
_RATE_HITS = defaultdict(deque)
_RATE_LOCK = threading.Lock()

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^\+?[0-9 ().-]{8,20}$")

FIELDS = {
    # nom du champ : (libellé, obligatoire, longueur max)
    "last_name": ("Nom", True, 80),
    "first_name": ("Prénom", True, 80),
    "email": ("Adresse email", True, 120),
    "phone": ("Téléphone", True, 20),
    "company_name": ("Nom de la société", True, 120),
    "job_title": ("Poste dans la société", True, 120),
    "website": ("Site web", True, 200),
    "city": ("Ville", True, 80),
    "service": ("Service", True, 80),
    "message": ("Message", True, 5000),
}


class CrmWebForm(http.Controller):

    @http.route(
        "/crm_web_form/cities",
        type="http",
        auth="public",
        methods=["GET"],
        cors="*",
        sitemap=False,
    )
    def cities(self, **kwargs):
        """Liste des villes connues (module agency_opening) pour l'autocomplétion du formulaire."""
        names = []
        if "agency.city" in request.env:
            names = sorted(set(request.env["agency.city"].sudo().search([]).mapped("name")))
        return request.make_json_response({"cities": names})

    @http.route(
        "/crm_web_form/lead",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
        cors="*",
        sitemap=False,
    )
    def create_lead(self, **post):
        if not self._origin_allowed():
            return self._error({"_form": "Origine non autorisée."}, 403)
        if self._rate_limited():
            _logger.warning(
                "Formulaire de contact externe : trop d'envois depuis %s",
                request.httprequest.remote_addr,
            )
            return self._error(
                {"_form": "Trop de demandes envoyées. Merci de réessayer dans quelques minutes."}, 429
            )

        # Pot de miel : champ caché que seuls les robots remplissent.
        if post.get("fax"):
            return request.make_json_response({"ok": True, "reference": None}, status=201)

        values = {key: (post.get(key) or "").strip() for key in FIELDS}
        errors = {}
        for key, (label, required, max_len) in FIELDS.items():
            if required and not values[key]:
                errors[key] = "%s obligatoire." % label
            elif len(values[key]) > max_len:
                errors[key] = "%s : %s caractères maximum." % (label, max_len)
        if values["email"] and "email" not in errors and not EMAIL_RE.match(values["email"]):
            errors["email"] = "Adresse email invalide."
        if values["phone"] and "phone" not in errors and not PHONE_RE.match(values["phone"]):
            errors["phone"] = "Numéro de téléphone invalide."
        if post.get("consent") not in ("on", "true", "1"):
            errors["consent"] = "Vous devez accepter les conditions générales d'utilisation."

        attachment = None
        upload = request.httprequest.files.get("attachment")
        if upload and upload.filename:
            mimetype = (upload.mimetype or "").lower()
            data = upload.read(MAX_FILE_SIZE + 1)
            if mimetype not in ALLOWED_TYPES:
                errors["attachment"] = "Format non accepté (PDF, image, Word ou Excel)."
            elif len(data) > MAX_FILE_SIZE:
                errors["attachment"] = "Fichier trop volumineux (10 Mo max.)."
            elif not data:
                errors["attachment"] = "Fichier vide."
            else:
                attachment = {"name": upload.filename[:200], "mimetype": mimetype, "data": data}

        if errors:
            return self._error(errors, 400)

        values["page_url"] = self._clean_url(post.get("page_url")) or self._clean_url(
            request.httprequest.referrer
        )
        values["origin"] = (
            request.httprequest.cookies.get("odoo_utm_source")
            or self._clean_url(post.get("referrer"))
            or ""
        )[:200]
        try:
            lead = self._create_lead(values, attachment)
        except Exception:
            _logger.exception("Formulaire de contact externe : échec de création du lead")
            return self._error(
                {"_form": "Une erreur est survenue, merci de réessayer plus tard."}, 500
            )
        _logger.info("Formulaire de contact externe : lead %s créé", lead.id)
        return request.make_json_response({"ok": True, "reference": lead.id}, status=201)

    # ------------------------------------------------------------------
    @staticmethod
    def _error(errors, status):
        return request.make_json_response({"ok": False, "errors": errors}, status=status)

    @staticmethod
    def _rate_limited():
        ip = request.httprequest.remote_addr or "?"
        now = time.monotonic()
        with _RATE_LOCK:
            hits = _RATE_HITS[ip]
            while hits and now - hits[0] > RATE_WINDOW:
                hits.popleft()
            if len(hits) >= RATE_LIMIT:
                return True
            hits.append(now)
            if len(_RATE_HITS) > 10000:
                _RATE_HITS.clear()
        return False

    @staticmethod
    def _origin_allowed():
        param = request.env["ir.config_parameter"].sudo().get_param("crm_web_form.allowed_origins") or ""
        allowed = {o.strip().rstrip("/") for o in param.split(",") if o.strip()}
        if not allowed:
            return True
        return (request.httprequest.headers.get("Origin") or "").rstrip("/") in allowed

    @staticmethod
    def _clean_url(url):
        """Lien http(s) sans paramètres ni ancre (ex. ?utm_source=chatgpt.com)."""
        url = (url or "").strip()
        if not re.match(r"^https?://[^\s]+$", url, re.I):
            return ""
        return re.split(r"[?#]", url, maxsplit=1)[0][:300]

    def _create_lead(self, v, attachment):
        env = request.env(su=True)
        full_name = ("%s %s" % (v["last_name"], v["first_name"])).strip()
        website = v["website"]
        if website and not re.match(r"^https?://", website, re.I):
            website = "https://" + website

        tag = env["crm.tag"].search([("name", "=", v["service"])], limit=1)
        if not tag:
            tag = env["crm.tag"].create({"name": v["service"]})
        team = env["crm.team"].search([("user_id", "!=", False)], order="sequence, id", limit=1)
        medium = env.ref("utm.utm_medium_website", raise_if_not_found=False)
        # Source = lien réel de la page du formulaire (et non le cookie utm_source).
        source = env["utm.source"]
        if v.get("page_url"):
            source = env["utm.source"].search([("name", "=", v["page_url"])], limit=1) or env[
                "utm.source"
            ].create({"name": v["page_url"]})
        use_leads = env.ref("crm.group_use_lead") in env.ref("base.group_user").all_implied_ids

        Lead = env["crm.lead"]
        # Module agency_opening : la demande entre dans le pipeline d'ouverture
        # d'agence ; agency_opening affecte le Sales à tour de rôle (RG1) et le notifie.
        agency_stage = env.ref("agency_opening.stage_agency_new", raise_if_not_found=False)
        is_agency = "is_agency_opening" in Lead._fields and bool(agency_stage)
        agency_vals = (
            {"is_agency_opening": True, "stage_id": agency_stage.id, "user_id": False}
            if is_agency
            else {}
        )

        # Ville : si elle correspond à une ville paramétrée, on renseigne aussi
        # zone et région (sert à l'affectation automatique du commercial).
        sector_vals = {}
        if "agency.city" in env:
            known = env["agency.city"].search([("name", "=ilike", v["city"])], limit=1)
            if known and "agency_city_id" in Lead._fields:
                sector_vals = {
                    "agency_city_id": known.id,
                    "agency_zone_id": known.zone_id.id,
                    "agency_region_id": known.region_id.id,
                }

        lead = Lead.with_context(mail_create_nosubscribe=True).create({
            "name": "%s - %s" % (v["service"], v["company_name"] or full_name),
            "type": "lead" if use_leads else "opportunity",
            "contact_name": full_name,
            "email_from": v["email"],
            "phone": v["phone"],
            "partner_name": v["company_name"],
            "function": v["job_title"],
            "website": website,
            "description": escape(v["message"]).replace("\n", Markup("<br/>")),
            "tag_ids": [(4, tag.id)],
            "team_id": team.id or False,
            # Assigné au responsable d'équipe : sinon le lead reste invisible
            # avec le filtre par défaut « Mon pipeline » du CRM.
            "user_id": team.user_id.id or False,
            "medium_id": medium.id if medium else False,
            "source_id": source.id or False,
            "city": v["city"],
            **agency_vals,
            **sector_vals,
        })


        if v.get("origin") and v["origin"] != v.get("page_url"):
            lead.message_post(
                body="Provenance du visiteur : %s" % v["origin"],
                message_type="comment",
                subtype_xmlid="mail.mt_note",
            )

        if attachment:
            att = env["ir.attachment"].create({
                "name": attachment["name"],
                "datas": base64.b64encode(attachment["data"]),
                "mimetype": attachment["mimetype"],
                "res_model": "crm.lead",
                "res_id": lead.id,
            })
            lead.message_post(
                body="Pièce jointe envoyée avec le formulaire de contact.",
                attachment_ids=att.ids,
                message_type="comment",
                subtype_xmlid="mail.mt_note",
            )
        return lead
