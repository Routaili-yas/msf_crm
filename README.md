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
| `deploy/install_crm.sh` | Installation et déploiement complets sur un serveur Ubuntu |
| `deploy/nginx/` | Exemple de proxy HTTPS nginx |

## Installation sur un serveur neuf (recommandé)

Prérequis : Ubuntu 22.04 ou 24.04, accès root, un nom de domaine pointant vers le serveur (enregistrement DNS A).

```bash
curl -fsSLO https://raw.githubusercontent.com/Routaili-yas/msf_crm/main/deploy/install_crm.sh
sudo bash install_crm.sh install --domain crm.exemple.ma --email admin@exemple.ma
```

Le script installe Docker, PostgreSQL 16 et Odoo 19, déploie les modules, configure nginx avec HTTPS
(Let's Encrypt), le pare-feu (22, 80, 443), la supervision (Uptime Kuma) et la sauvegarde quotidienne.
Les identifiants générés sont dans `/opt/msf_crm/IDENTIFIANTS.txt` (lisible par root uniquement).

Sans nom de domaine, HTTPS directement sur l'adresse IP (certificat auto-signé : le navigateur
affiche une alerte à accepter une fois) :

```bash
sudo bash install_crm.sh install --ip 203.0.113.10
```

Reprise des données d'un serveur existant (sauvegardes produites par `backup.sh`) :

```bash
sudo bash install_crm.sh install --domain crm.exemple.ma --email admin@exemple.ma \
     --restore-db crm_AAAAMMJJ_HHMM.dump --restore-files filestore_AAAAMMJJ_HHMM.tgz
```

| Commande | Effet |
|---|---|
| `install_crm.sh update` | Sauvegarde, récupère la dernière version du code, met à jour les modules |
| `install_crm.sh backup` | Sauvegarde immédiate (base + fichiers) |
| `install_crm.sh api-key "Nom"` | Génère une clé pour l'API des leads (valable 1 an) |
| `install_crm.sh status` | État des services |

Copie externe des sauvegardes : `BACKUP_REMOTE=utilisateur@serveur:/chemin` dans `/etc/default/msf_crm_backup`.

## Installation manuelle (serveur existant)

1. Copier `.env.example` en `.env` et `config/odoo.conf.example` en `config/odoo.conf`, puis renseigner les secrets.
2. `docker compose up -d`
3. Installer les modules : `odoo -d <base> -i agency_opening,crm_web_form,crm_lead_api --stop-after-init`

Versions : Odoo 19 Community, PostgreSQL 16.

## Sécurité

Aucun secret, aucune donnée et aucune sauvegarde ne doivent être ajoutés à ce dépôt (voir `.gitignore`).
