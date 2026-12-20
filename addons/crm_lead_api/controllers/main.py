"""API REST de création de leads « ouverture d'agence » (libellés en anglais).

Authentification : clé d'API Odoo de portée ``crm_lead_api``, envoyée dans
``Authorization: Bearer <key>`` (ou ``X-API-Key``). La clé appartient à un
compte technique membre du groupe « Lead API (intégration) ». Une clé de cette
portée ne donne accès à rien d'autre dans Odoo (ni RPC, ni interface).

    GET  /api/v1/ping              vérifier la clé
    GET  /api/v1/reference         valeurs autorisées (services, sources, villes, listes)
    POST /api/v1/leads             créer un lead (JSON, fichiers en base64)
    GET  /api/v1/leads/<id>        état d'un lead créé par ce client
"""

import base64
import binascii
import logging
import re
import threading
import time
from collections import defaultdict, deque

from markupsafe import Markup, escape

from odoo import http
from odoo.exceptions import ValidationError
from odoo.http import request

_logger = logging.getLogger(__name__)

API_SCOPE = "crm_lead_api"
GROUP_XMLID = "crm_lead_api.group_lead_api"

MAX_BODY = 40 * 1024 * 1024          # requête complète
MAX_FILE = 10 * 1024 * 1024          # par fichier (après décodage)
MAX_PHOTOS = 10
MAX_ATTACHMENTS = 10
RATE_LIMIT, RATE_WINDOW = 60, 60     # 60 requêtes / minute / clé (par processus)
_HITS = defaultdict(deque)
_LOCK = threading.Lock()

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^\+?[0-9 ().-]{8,20}$")

IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
DOC_TYPES = IMAGE_TYPES | {
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
# Signatures de fichiers : le type annoncé doit correspondre au contenu réel
MAGIC = {
    "image/jpeg": [b"\xff\xd8\xff"],
    "image/png": [b"\x89PNG\r\n\x1a\n"],
    "image/webp": [b"RIFF"],
    "application/pdf": [b"%PDF"],
    "application/msword": [b"\xd0\xcf\x11\xe0"],
    "application/vnd.ms-excel": [b"\xd0\xcf\x11\xe0"],
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": [b"PK\x03\x04"],
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": [b"PK\x03\x04"],
}
EXT_TYPES = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp",
    "pdf": "application/pdf", "doc": "application/msword", "xls": "application/vnd.ms-excel",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

SERVICES = {
    "agency_opening": "Devenir partenaire / Ouvrir une agence",
    "money_transfer": "Transfert d'argent",
    "bill_payment": "Paiement de factures",
    "business_solutions": "Solutions entreprises",
    "partnership": "Partenariat",
    "other": "Autre demande",
}
# Canal d'origine du candidat -> (xmlid du medium Odoo, nom à créer s'il n'existe pas)
SOURCES = {
    "website": ("utm.utm_medium_website", "Website"),
    "facebook": ("utm.utm_medium_facebook", "Facebook"),
    "instagram": (None, "Instagram"),
    "linkedin": ("utm.utm_medium_linkedin", "LinkedIn"),
    "tiktok": (None, "TikTok"),
    "youtube": (None, "YouTube"),
    "x": ("utm.utm_medium_twitter", "X"),
    "whatsapp": (None, "WhatsApp"),
    "google_ads": ("utm.utm_medium_google_adwords", "Google Adwords"),
    "email": ("utm.utm_medium_email", "Email"),
    "phone": ("utm.utm_medium_phone", "Phone"),
    "arrawaj": (None, "Arrawaj"),
    "other": ("crm_lead_api.utm_medium_api", "API"),
}
SOURCE_LABELS = {
    "website": "Website", "facebook": "Facebook", "instagram": "Instagram", "linkedin": "LinkedIn",
    "tiktok": "TikTok", "youtube": "YouTube", "x": "X (Twitter)", "whatsapp": "WhatsApp",
    "google_ads": "Google Ads", "email": "Email campaign", "phone": "Phone call",
    "arrawaj": "Arrawaj prospect portal", "other": "Other",
}
URL_RE = re.compile(r"^https?://[^\s/$.?#][^\s]*$", re.I)

LEGAL_FORMS = {
    "sarl": "sarl", "sarl_au": "sarlau", "sa": "sa", "snc": "snc",
    "individual": "physique", "auto_entrepreneur": "auto",
}
EDUCATION = {
    "none": "none", "primary": "primary", "middle_school": "middle", "high_school": "high",
    "baccalaureate": "bac", "bac_plus_2": "bac2", "bachelor": "bac3", "bac_plus_4": "bac4",
    "master": "bac5", "doctorate": "doctorate",
}
STATUSES = {
    "new": "New lead", "qualification": "Qualification", "qualified": "Qualified",
    "non_qualified": "Not qualified", "committee": "Validation committee",
    "principle": "Agreement in principle", "documents": "Documents requested",
    "adv": "Document review", "start": "Onboarding",
}

# Champs texte : nom API -> (obligatoire, longueur max)
TEXT_FIELDS = {
    "first_name": (True, 80),
    "last_name": (True, 80),
    "email": (False, 120),
    "phone": (True, 20),
    "company_name": (True, 120),
    "job_title": (False, 120),
    "website": (False, 200),
    "city": (True, 80),
    "message": (True, 5000),
    "external_id": (False, 100),
    "street": (False, 200),
    "zip": (False, 20),
    "owner_name": (False, 120),
    "trade_register_number": (False, 50),
    "trade_register_city": (False, 80),
    "tax_id": (False, 50),
    "ice": (False, 15),
    "patent_number": (False, 50),
    "id_card_number": (False, 20),
    # Portail prospects (CP / réseau Arrawaj)
    "agent_name": (False, 120),
    "agent_id": (False, 50),
    "agent_branch": (False, 120),
    "region": (False, 80),
    "business_activity": (False, 120),
}


class ApiError(Exception):
    def __init__(self, status, code, message, details=None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


def _json(data, status=200):
    resp = request.make_json_response(data, status=status)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _error(err):
    body = {"error": {"code": err.code, "message": err.message}}
    if err.details:
        body["error"]["details"] = err.details
    return _json(body, err.status)


class CrmLeadApi(http.Controller):

    # ------------------------------------------------------------------ auth
    def _authenticate(self):
        auth = request.httprequest.headers.get("Authorization", "")
        key = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        key = key or (request.httprequest.headers.get("X-API-Key") or "").strip()
        if not key:
            raise ApiError(401, "unauthorized", "Missing API key (Authorization: Bearer <key>).")
        uid = request.env["res.users.apikeys"].sudo()._check_credentials(scope=API_SCOPE, key=key)
        if not uid:
            _logger.warning("Lead API: invalid API key from %s", request.httprequest.remote_addr)
            raise ApiError(401, "unauthorized", "Invalid, expired or revoked API key.")
        user = request.env["res.users"].sudo().browse(uid)
        if not user.has_group(GROUP_XMLID):
            raise ApiError(403, "forbidden", "This API key is not allowed to use the Lead API.")
        self._rate_limit(f"user:{uid}")
        return user

    @staticmethod
    def _rate_limit(bucket):
        now = time.monotonic()
        with _LOCK:
            hits = _HITS[bucket]
            while hits and now - hits[0] > RATE_WINDOW:
                hits.popleft()
            if len(hits) >= RATE_LIMIT:
                raise ApiError(429, "rate_limited", "Too many requests. Retry in a minute.")
            hits.append(now)

    def _call(self, fn, *args):
        try:
            return fn(*args)
        except ApiError as err:
            return _error(err)
        except Exception:
            _logger.exception("Lead API: unexpected error")
            return _error(ApiError(500, "server_error", "Unexpected server error. Please retry later."))

    # ------------------------------------------------------------- routes
    @http.route("/api/v1/ping", type="http", auth="public", methods=["GET"], csrf=False, sitemap=False)
    def ping(self, **kw):
        return self._call(lambda: _json({"ok": True, "client": self._authenticate().name}))

    @http.route("/api/v1/reference", type="http", auth="public", methods=["GET"], csrf=False, sitemap=False)
    def reference(self, **kw):
        def run():
            self._authenticate()
            cities = sorted(set(request.env["agency.city"].sudo().search([]).mapped("name")))
            return _json({
                "services": list(SERVICES),
                "sources": SOURCE_LABELS,
                "legal_forms": list(LEGAL_FORMS),
                "education_levels": list(EDUCATION),
                "statuses": STATUSES,
                "cities": cities,
                "regions": request.env["agency.region"].sudo().search([]).mapped("name"),
                "limits": {
                    "max_file_size_mb": MAX_FILE // (1024 * 1024),
                    "max_request_size_mb": MAX_BODY // (1024 * 1024),
                    "max_premises_photos": MAX_PHOTOS,
                    "max_attachments": MAX_ATTACHMENTS,
                    "image_types": sorted(IMAGE_TYPES),
                    "attachment_types": sorted(DOC_TYPES),
                    "requests_per_minute": RATE_LIMIT,
                },
            })
        return self._call(run)

    @http.route("/api/v1/leads/<int:lead_id>", type="http", auth="public", methods=["GET"], csrf=False, sitemap=False)
    def get_lead(self, lead_id, **kw):
        def run():
            user = self._authenticate()
            lead = request.env["crm.lead"].sudo().with_context(active_test=False).search(
                [("id", "=", lead_id), ("api_client", "=", user.login)], limit=1)
            if not lead:
                raise ApiError(404, "not_found", "No lead with this id was created by your API key.")
            return _json(self._lead_payload(lead))
        return self._call(run)

    @http.route("/api/v1/leads", type="http", auth="public", methods=["POST"], csrf=False, sitemap=False)
    def create_lead(self, **kw):
        return self._call(self._create)

    # ------------------------------------------------------------ creation
    def _create(self):
        user = self._authenticate()
        hr = request.httprequest
        if (hr.content_length or 0) > MAX_BODY:
            raise ApiError(413, "payload_too_large", f"Request body exceeds {MAX_BODY // 1048576} MB.")
        if "json" not in (hr.mimetype or ""):
            raise ApiError(415, "unsupported_media_type", "Send the body as application/json.")
        try:
            data = hr.get_json(force=True)
        except Exception:
            raise ApiError(400, "invalid_json", "The request body is not valid JSON.")
        if not isinstance(data, dict):
            raise ApiError(400, "invalid_json", "The JSON body must be an object.")

        values, files, errors = self._validate(data)
        if errors:
            raise ApiError(422, "validation_error", "Some fields are missing or invalid.", errors)

        env = request.env(user=user.id, su=True)
        Lead = env["crm.lead"].with_context(active_test=False)
        if values.get("external_id"):
            dup = Lead.search([("api_client", "=", user.login),
                               ("api_external_ref", "=", values["external_id"])], limit=1)
            if dup:
                raise ApiError(409, "duplicate", "A lead with this external_id already exists.",
                               {"id": dup.id, "reference": f"LEAD-{dup.id:06d}"})
        try:
            lead = self._create_lead(env, user, values, files)
        except ValidationError as exc:
            raise ApiError(422, "validation_error", str(exc.args[0] if exc.args else exc))
        _logger.info("Lead API: lead %s created by %s", lead.id, user.login)
        return _json(self._lead_payload(lead), 201)

    def _validate(self, data):
        errors, values = {}, {}
        for name, (required, max_len) in TEXT_FIELDS.items():
            raw = data.get(name)
            if raw is None or raw == "":
                if required:
                    errors[name] = "This field is required."
                continue
            if not isinstance(raw, (str, int, float)) or isinstance(raw, bool):
                errors[name] = "Must be a string."
                continue
            val = str(raw).strip()
            if required and not val:
                errors[name] = "This field is required."
            elif len(val) > max_len:
                errors[name] = f"Maximum {max_len} characters."
            else:
                values[name] = val
        if "email" in values and not EMAIL_RE.match(values["email"]):
            errors["email"] = "Invalid email address."
        if "phone" in values and not PHONE_RE.match(values["phone"]):
            errors["phone"] = "Invalid phone number (8 to 20 digits, optional leading +)."
        if "ice" in values and not re.fullmatch(r"\d{15}", values["ice"]):
            errors["ice"] = "ICE must be exactly 15 digits."

        if data.get("consent") is not True:
            errors["consent"] = "Must be true: the applicant accepted the terms and the processing of personal data."

        service = data.get("service")
        if not service:
            errors["service"] = "This field is required."
        elif service not in SERVICES:
            errors["service"] = f"Must be one of: {', '.join(SERVICES)}."
        else:
            values["service"] = service

        source = data.get("source")
        if not source:
            errors["source"] = "This field is required."
        elif source not in SOURCES:
            errors["source"] = f"Must be one of: {', '.join(SOURCES)}."
        else:
            values["source"] = source
        source_url = data.get("source_url")
        if source_url not in (None, ""):
            if not isinstance(source_url, str) or len(source_url.strip()) > 500 or not URL_RE.match(source_url.strip()):
                errors["source_url"] = "Must be a full http(s) link, max 500 characters."
            else:
                values["source_url"] = source_url.strip()

        for name, mapping in (("legal_form", LEGAL_FORMS), ("education_level", EDUCATION)):
            val = data.get(name)
            if val in (None, ""):
                continue
            if val not in mapping:
                errors[name] = f"Must be one of: {', '.join(mapping)}."
            else:
                values[name] = mapping[val]

        for name, lo, hi in (("latitude", -90, 90), ("longitude", -180, 180)):
            val = data.get(name)
            if val in (None, ""):
                continue
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not lo <= val <= hi:
                errors[name] = f"Must be a number between {lo} and {hi}."
            else:
                values[name] = float(val)
        if ("latitude" in values) != ("longitude" in values) and not {"latitude", "longitude"} & set(errors):
            errors["latitude" if "latitude" not in values else "longitude"] = "Latitude and longitude go together."

        cap = data.get("share_capital")
        if cap not in (None, ""):
            if isinstance(cap, bool) or not isinstance(cap, (int, float)) or cap < 0:
                errors["share_capital"] = "Must be a positive number (MAD)."
            else:
                values["share_capital"] = float(cap)

        files = {"id_card": None, "premises_photos": [], "attachments": []}
        if data.get("id_card") not in (None, ""):
            f = self._decode_file(data["id_card"], "id_card", DOC_TYPES, errors)
            if f:
                files["id_card"] = f
        for name, allowed, limit in (("premises_photos", IMAGE_TYPES, MAX_PHOTOS),
                                     ("attachments", DOC_TYPES, MAX_ATTACHMENTS)):
            items = data.get(name)
            if items in (None, ""):
                continue
            if not isinstance(items, list):
                errors[name] = "Must be a list of files."
                continue
            if len(items) > limit:
                errors[name] = f"Maximum {limit} files."
                continue
            for i, item in enumerate(items):
                f = self._decode_file(item, f"{name}[{i}]", allowed, errors)
                if f:
                    files[name].append(f)
        return values, files, errors

    @staticmethod
    def _decode_file(item, label, allowed, errors):
        if not isinstance(item, dict):
            errors[label] = 'Must be an object {"filename": ..., "content_base64": ...}.'
            return None
        name = str(item.get("filename") or "").strip().replace("/", "_").replace("\\", "_")[:150]
        content = item.get("content_base64")
        if not name or not isinstance(content, str) or not content:
            errors[label] = "filename and content_base64 are required."
            return None
        if content.startswith("data:") and "," in content:
            content = content.split(",", 1)[1]
        try:
            raw = base64.b64decode(content, validate=True)
        except (binascii.Error, ValueError):
            errors[label] = "content_base64 is not valid base64."
            return None
        if not raw:
            errors[label] = "The file is empty."
            return None
        if len(raw) > MAX_FILE:
            errors[label] = f"File exceeds {MAX_FILE // 1048576} MB."
            return None
        mimetype = EXT_TYPES.get(name.rsplit(".", 1)[-1].lower() if "." in name else "")
        if mimetype not in allowed:
            kinds = "JPG, PNG or WEBP images" if allowed == IMAGE_TYPES else "PDF, JPG, PNG, WEBP, Word or Excel files"
            errors[label] = f"Unsupported file type: only {kinds}."
            return None
        if not any(raw.startswith(sig) for sig in MAGIC[mimetype]):
            errors[label] = "The file content does not match its extension."
            return None
        return {"name": name, "data": raw, "mimetype": mimetype}

    def _create_lead(self, env, user, v, files):
        Lead = env["crm.lead"]
        full_name = f"{v['last_name']} {v['first_name']}".strip()
        service_label = SERVICES[v["service"]]
        website = v.get("website")
        if website and not re.match(r"^https?://", website, re.I):
            website = "https://" + website

        tag = env["crm.tag"].search([("name", "=", service_label)], limit=1) or env["crm.tag"].create(
            {"name": service_label})
        team = env["crm.team"].search([("user_id", "!=", False)], order="sequence, id", limit=1)
        medium_xmlid, medium_name = SOURCES[v["source"]]
        medium = (env.ref(medium_xmlid, raise_if_not_found=False) if medium_xmlid else None) or env[
            "utm.medium"].search([("name", "=", medium_name)], limit=1) or env["utm.medium"].create(
            {"name": medium_name})
        # Source Odoo = lien exact (page, publication, publicité) ; à défaut, le canal
        source_name = v.get("source_url") or SOURCE_LABELS[v["source"]]
        source = env["utm.source"].search([("name", "=", source_name)], limit=1) or env["utm.source"].create(
            {"name": source_name})
        stage = env.ref("agency_opening.stage_agency_new")

        vals = {
            "name": f"{service_label} - {v['company_name']}",
            "type": "opportunity",
            "is_agency_opening": True,
            "stage_id": stage.id,
            "user_id": False,
            "team_id": team.id or False,
            "contact_name": full_name,
            "email_from": v.get("email"),
            "phone": v["phone"],
            "partner_name": v["company_name"],
            "function": v.get("job_title"),
            "website": website,
            "city": v["city"],
            "street": v.get("street"),
            "zip": v.get("zip"),
            "description": escape(v["message"]).replace("\n", Markup("<br/>")),
            "tag_ids": [(4, tag.id)],
            "medium_id": medium.id,
            "source_id": source.id,
            "api_source": v["source"],
            "api_source_url": v.get("source_url"),
            "api_client": user.login,
            "api_external_ref": v.get("external_id"),
            "company_owner": v.get("owner_name"),
            "company_legal_type": v.get("legal_form"),
            "company_rc_number": v.get("trade_register_number"),
            "company_rc_court": v.get("trade_register_city"),
            "company_if": v.get("tax_id"),
            "company_ice": v.get("ice"),
            "company_patente": v.get("patent_number"),
            "company_capital": v.get("share_capital"),
            "contact_cin": v.get("id_card_number"),
            "contact_education_level": v.get("education_level"),
            "premises_latitude": v.get("latitude"),
            "premises_longitude": v.get("longitude"),
            "referral_agent_name": v.get("agent_name"),
            "referral_agent_code": v.get("agent_id"),
            "referral_agent_branch": v.get("agent_branch"),
            "referral_region": v.get("region"),
            "business_activity": v.get("business_activity"),
        }
        city = env["agency.city"].search([("name", "=ilike", v["city"])], limit=1)
        if city:
            vals.update({"agency_city_id": city.id, "agency_zone_id": city.zone_id.id,
                         "agency_region_id": city.region_id.id})
        elif v.get("region"):
            region = env["agency.region"].search([("name", "=ilike", v["region"])], limit=1)
            if region:
                vals["agency_region_id"] = region.id
        if files["id_card"]:
            vals.update({"contact_cin_file": base64.b64encode(files["id_card"]["data"]),
                         "contact_cin_filename": files["id_card"]["name"]})
        vals = {k: val for k, val in vals.items() if val not in (None, "")}

        lead = Lead.with_context(mail_create_nosubscribe=True).create(vals)

        Attachment = env["ir.attachment"]
        def attach(f):
            return Attachment.create({"name": f["name"], "datas": base64.b64encode(f["data"]),
                                      "mimetype": f["mimetype"], "res_model": "crm.lead", "res_id": lead.id})
        if files["premises_photos"]:
            photos = Attachment.browse([attach(f).id for f in files["premises_photos"]])
            lead.with_context(agency_workflow=True).write({"premises_photo_ids": [(6, 0, photos.ids)]})
        docs = Attachment.browse([attach(f).id for f in files["attachments"]])
        lead.message_post(
            body=Markup("Lead créé via l'API par <b>%s</b>%s.<br/>Provenance : <b>%s</b>%s") % (
                user.name,
                Markup(" (référence externe : %s)") % v["external_id"] if v.get("external_id") else "",
                SOURCE_LABELS[v["source"]],
                Markup(' — <a href="%s" target="_blank" rel="noopener noreferrer">%s</a>') % (
                    v["source_url"], v["source_url"]) if v.get("source_url") else ""),
            attachment_ids=docs.ids, message_type="comment", subtype_xmlid="mail.mt_note",
        )
        return lead

    @staticmethod
    def _lead_payload(lead):
        status = lead.agency_status or "new"
        return {
            "id": lead.id,
            "reference": f"LEAD-{lead.id:06d}",
            "external_id": lead.api_external_ref or None,
            "status": status,
            "status_label": STATUSES.get(status, status),
            "source": lead.api_source or None,
            "source_url": lead.api_source_url or None,
            "assigned_sales": lead.agency_sales_id.name or None,
            "city_matched": bool(lead.agency_city_id),
            "created_at": lead.create_date.strftime("%Y-%m-%dT%H:%M:%SZ") if lead.create_date else None,
        }
