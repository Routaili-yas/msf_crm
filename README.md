# CRM MSF — Odoo 19

CRM de Maymouna Services Financiers pour le processus d'ouverture des points de service :
réception des demandes, qualification, visite du local, comité de validation, accord de principe
et contrat cadre générés automatiquement, collecte et contrôle des pièces, démarrage.

## Contenu

| Dossier / fichier | Rôle |
|---|---|
| `addons/agency_opening` | Processus d'ouverture d'agence (pipeline E1 à E8, rôles, documents, paramétrage) |
| `addons/crm_web_form` | Formulaire de contact public créant les leads |
| `addons/crm_lead_api` | API REST de création de leads (`/api/v1/leads`), authentification par clé |
| `docker-compose.yml` | Conteneur Odoo 19 (la base PostgreSQL 16 est un service séparé) |
| `.env.example` | Variables d'environnement à recopier dans `.env` |
| `config/odoo.conf.example` | Configuration Odoo à recopier dans `config/odoo.conf` |
| `backup/backup_crm.sh` | Sauvegarde quotidienne de la base et des fichiers (30 jours) |
| `deploy/nginx/` | Exemple de proxy HTTPS nginx |

## Installation

1. Copier `.env.example` en `.env` et `config/odoo.conf.example` en `config/odoo.conf`, puis renseigner les secrets.
2. `docker compose up -d`
3. Installer les modules : `odoo -d <base> -i agency_opening,crm_web_form,crm_lead_api --stop-after-init`

Versions : Odoo 19 Community, PostgreSQL 16.

## Sécurité

Aucun secret, aucune donnée et aucune sauvegarde ne doivent être ajoutés à ce dépôt (voir `.gitignore`).
