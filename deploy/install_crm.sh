#!/usr/bin/env bash
# =============================================================================
#  CRM MSF (Odoo 19) — installation et déploiement sur un serveur Ubuntu
#
#  Installation complète (serveur neuf, Ubuntu 22.04 / 24.04, en root) :
#     sudo bash install_crm.sh install --domain crm.exemple.ma --email admin@exemple.ma
#
#  Sans nom de domaine, HTTPS sur l'adresse IP (certificat auto-signé) :
#     sudo bash install_crm.sh install --ip 203.0.113.10
#
#  Reprise des données d'un serveur existant :
#     sudo bash install_crm.sh install --domain crm.exemple.ma --email admin@exemple.ma \
#          --restore-db crm.dump --restore-files filestore.tgz
#
#  Autres commandes :
#     sudo bash install_crm.sh update               # récupère le code et met à jour les modules
#     sudo bash install_crm.sh backup               # sauvegarde immédiate
#     sudo bash install_crm.sh api-key "Portail"    # génère une clé pour l'API des leads
#     sudo bash install_crm.sh status               # état des services
#
#  Sécurité appliquée : base PostgreSQL non exposée et compte Odoo sans droits
#  super-utilisateur, secrets aléatoires (fichier 600), pare-feu (22/80/443),
#  HTTPS Let's Encrypt, gestionnaire de bases désactivé, sauvegarde quotidienne.
# =============================================================================
set -Eeuo pipefail

# ----------------------------------------------------------------- paramètres
INSTALL_DIR="/opt/msf_crm"
REPO_URL="https://github.com/Routaili-yas/msf_crm.git"
BRANCH="main"
DOMAIN=""
PUBLIC_IP=""
EMAIL=""
DB_NAME="crm"
HTTP_PORT="8069"
BUS_PORT="8072"
RESTORE_DB=""
RESTORE_FILES=""
WITH_HTTPS=1
WITH_SYSTEM=1
WITH_MONITORING=1
ODOO_IMAGE="odoo:19"
PG_IMAGE="postgres:16"
MODULES="crm,agency_opening,crm_web_form,crm_lead_api,auth_totp"
BACKUP_DIR="/var/backups/msf_crm"
BACKUP_KEEP_DAYS=30

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m OK\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m !!\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mERREUR\033[0m %s\n' "$*" >&2; exit 1; }
trap 'die "échec à la ligne $LINENO : $BASH_COMMAND"' ERR

# Affiche le bloc de commentaires d'en-tête (s'arrête à la première ligne de code)
usage() { awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "$0"; exit "${1:-0}"; }

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --domain) DOMAIN="$2"; shift 2 ;;
            --email) EMAIL="$2"; shift 2 ;;
            --ip) PUBLIC_IP="$2"; shift 2 ;;
            --dir) INSTALL_DIR="$2"; shift 2 ;;
            --repo) REPO_URL="$2"; shift 2 ;;
            --branch) BRANCH="$2"; shift 2 ;;
            --db-name) DB_NAME="$2"; shift 2 ;;
            --http-port) HTTP_PORT="$2"; shift 2 ;;
            --bus-port) BUS_PORT="$2"; shift 2 ;;
            --restore-db) RESTORE_DB="$(readlink -f "$2")"; shift 2 ;;
            --restore-files) RESTORE_FILES="$(readlink -f "$2")"; shift 2 ;;
            --no-https) WITH_HTTPS=0; shift ;;
            --no-monitoring) WITH_MONITORING=0; shift ;;
            --skip-system) WITH_SYSTEM=0; WITH_HTTPS=0; shift ;;   # tests : ni apt, ni pare-feu, ni nginx
            -h|--help) usage 0 ;;
            *) die "option inconnue : $1 (voir --help)" ;;
        esac
    done
}

# Variables dérivées de INSTALL_DIR (après lecture des options)
paths() {
    SRC_DIR="$INSTALL_DIR/src"
    ENV_FILE="$INSTALL_DIR/.env"
    CRED_FILE="$INSTALL_DIR/IDENTIFIANTS.txt"
    COMPOSE="docker compose --project-directory $INSTALL_DIR -f $INSTALL_DIR/docker-compose.yml"
}

require_root() { [[ $EUID -eq 0 ]] || die "lancez ce script en root (sudo)."; }
rand() { python3 -c "import secrets,string,sys; a=string.ascii_letters+string.digits; print(''.join(secrets.choice(a) for _ in range(int(sys.argv[1]))))" "${1:-32}"; }

# --------------------------------------------------------------- 1. système
install_system() {
    [[ $WITH_SYSTEM -eq 1 ]] || { warn "étape système ignorée (--skip-system)"; return; }
    . /etc/os-release
    [[ "$ID" == "ubuntu" ]] || die "Ubuntu 22.04 ou 24.04 requis (détecté : $PRETTY_NAME)."
    log "Paquets système"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq ca-certificates curl git gnupg ufw nginx certbot python3-certbot-nginx \
        fail2ban unattended-upgrades >/dev/null
    if ! command -v docker >/dev/null; then
        log "Docker Engine (dépôt officiel)"
        install -m 0755 -d /etc/apt/keyrings
        curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
        chmod a+r /etc/apt/keyrings/docker.asc
        echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
            > /etc/apt/sources.list.d/docker.list
        apt-get update -qq
        apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-compose-plugin >/dev/null
    fi
    systemctl enable --now docker >/dev/null
    dpkg-reconfigure -f noninteractive unattended-upgrades >/dev/null 2>&1 || true
    systemctl enable --now fail2ban >/dev/null 2>&1 || true

    log "Pare-feu : SSH, HTTP et HTTPS uniquement"
    ufw default deny incoming >/dev/null
    ufw default allow outgoing >/dev/null
    ufw allow OpenSSH >/dev/null
    ufw allow 80/tcp >/dev/null
    ufw allow 443/tcp >/dev/null
    ufw --force enable >/dev/null
    ok "système prêt"
}

# ------------------------------------------------------------------ 2. code
fetch_code() {
    command -v docker >/dev/null || die "Docker est requis."
    docker compose version >/dev/null 2>&1 || die "le plugin docker compose est requis."
    mkdir -p "$INSTALL_DIR"
    if [[ -d "$SRC_DIR/.git" ]]; then
        log "Mise à jour du code ($BRANCH)"
        git -C "$SRC_DIR" fetch -q origin "$BRANCH"
        git -C "$SRC_DIR" checkout -q "$BRANCH"
        git -C "$SRC_DIR" reset -q --hard "origin/$BRANCH"
    else
        log "Récupération du code : $REPO_URL ($BRANCH)"
        git clone -q --branch "$BRANCH" "$REPO_URL" "$SRC_DIR"
    fi
    [[ -d "$SRC_DIR/addons/agency_opening" ]] || die "modules introuvables dans $SRC_DIR/addons."
    ok "code : $(git -C "$SRC_DIR" log -1 --format='%h %s')"
}

# --------------------------------------------------------- 3. configuration
write_config() {
    if [[ -f "$ENV_FILE" ]]; then
        log "Secrets existants conservés ($ENV_FILE)"
    else
        log "Génération des secrets"
        umask 077
        cat > "$ENV_FILE" <<EOF
# Généré le $(date -Is) — ne pas versionner, ne pas partager
PG_SUPER_PASSWORD=$(rand 32)
DB_USER=odoo
DB_PASSWORD=$(rand 32)
DB_NAME=$DB_NAME
ODOO_MASTER_PASSWORD=$(rand 32)
ODOO_ADMIN_PASSWORD=$(rand 16)
HTTP_PORT=$HTTP_PORT
BUS_PORT=$BUS_PORT
DOMAIN=$DOMAIN
EOF
        umask 022
    fi
    chmod 600 "$ENV_FILE"
    # shellcheck disable=SC1090
    set -a; . "$ENV_FILE"; set +a

    local cpus workers
    cpus=$(nproc)
    workers=$(( cpus * 2 > 8 ? 8 : cpus * 2 )); (( workers < 2 )) && workers=2

    mkdir -p "$INSTALL_DIR"/{config,db-data,web-data}
    chown -R 100:101 "$INSTALL_DIR/web-data"    # utilisateur odoo (uid 100) de l'image officielle
    umask 077
    cat > "$INSTALL_DIR/config/odoo.conf" <<EOF
[options]
admin_passwd = $ODOO_MASTER_PASSWORD
db_host = db
db_port = 5432
db_user = $DB_USER
db_password = $DB_PASSWORD
db_name = $DB_NAME
dbfilter = ^$DB_NAME\$
list_db = False
addons_path = /usr/lib/python3/dist-packages/odoo/addons,/mnt/extra-addons
data_dir = /var/lib/odoo
proxy_mode = $([[ $WITH_HTTPS -eq 1 || -n "$DOMAIN" || -n "$PUBLIC_IP" ]] && echo True || echo False)
workers = $workers
max_cron_threads = 1
gevent_port = 8072
limit_memory_soft = 1610612736
limit_memory_hard = 2147483648
limit_time_cpu = 600
limit_time_real = 1200
log_level = info
without_demo = all
EOF
    umask 022
    chown 100:101 "$INSTALL_DIR/config/odoo.conf"; chmod 600 "$INSTALL_DIR/config/odoo.conf"

    cat > "$INSTALL_DIR/docker-compose.yml" <<EOF
# CRM MSF — généré par install_crm.sh
name: msf_crm
services:
  db:
    image: $PG_IMAGE
    restart: unless-stopped
    environment:
      POSTGRES_USER: postgres
      POSTGRES_PASSWORD: \${PG_SUPER_PASSWORD}
      POSTGRES_DB: postgres
    volumes:
      - ./db-data:/var/lib/postgresql/data
    # Aucun port publié : la base n'est joignable que par Odoo sur le réseau interne
    networks: [internal]
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres -d postgres"]
      interval: 10s
      timeout: 5s
      retries: 10

  odoo:
    image: $ODOO_IMAGE
    restart: unless-stopped
    depends_on:
      db:
        condition: service_healthy
    command: ["odoo", "--config=/etc/odoo/odoo.conf"]
    volumes:
      - ./web-data:/var/lib/odoo
      - ./src/addons:/mnt/extra-addons:ro
      - ./config:/etc/odoo:ro
    # Exposé uniquement en local : l'accès public passe par nginx (HTTPS)
    ports:
      - "127.0.0.1:\${HTTP_PORT}:8069"
      - "127.0.0.1:\${BUS_PORT}:8072"
    networks: [internal, egress]
EOF
    if [[ $WITH_MONITORING -eq 1 ]]; then
        cat >> "$INSTALL_DIR/docker-compose.yml" <<'EOF'

  # Supervision (Uptime Kuma) : accessible par tunnel SSH sur 127.0.0.1:3001
  monitoring:
    image: louislam/uptime-kuma:1
    restart: unless-stopped
    volumes:
      - ./monitoring-data:/app/data
    ports:
      - "127.0.0.1:3001:3001"
    networks: [egress]
EOF
    fi
    cat >> "$INSTALL_DIR/docker-compose.yml" <<'EOF'

networks:
  internal:
    internal: true      # pas d'accès Internet pour la base
  egress: {}
EOF
    ok "configuration écrite dans $INSTALL_DIR"
}

# --------------------------------------------------------- 4. base de données
psql_super() { $COMPOSE exec -T db psql -v ON_ERROR_STOP=1 -U postgres -d postgres "$@"; }

prepare_database() {
    log "Démarrage de PostgreSQL"
    $COMPOSE up -d db >/dev/null
    for _ in $(seq 1 30); do $COMPOSE exec -T db pg_isready -U postgres -d postgres >/dev/null 2>&1 && break; sleep 2; done
    # Rôle applicatif SANS droits super-utilisateur (leçon de l'incident du 7 novembre 2026)
    psql_super -q <<EOF
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '$DB_USER') THEN
    CREATE ROLE "$DB_USER" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD '$DB_PASSWORD';
  ELSE
    ALTER ROLE "$DB_USER" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD '$DB_PASSWORD';
  END IF;
END \$\$;
EOF
    if psql_super -tAc "SELECT 1 FROM pg_database WHERE datname='$DB_NAME'" | grep -q 1; then
        DB_EXISTS=1
        log "Base $DB_NAME déjà présente : conservée"
    else
        DB_EXISTS=0
        psql_super -q -c "CREATE DATABASE \"$DB_NAME\" OWNER \"$DB_USER\" ENCODING 'UTF8' TEMPLATE template0;"
        # Base neuve : extensions utiles à Odoo (en reprise, elles viennent de la sauvegarde)
        if [[ -z "$RESTORE_DB" ]]; then
            $COMPOSE exec -T db psql -v ON_ERROR_STOP=1 -U postgres -d "$DB_NAME" -q \
                -c "CREATE EXTENSION IF NOT EXISTS unaccent; CREATE EXTENSION IF NOT EXISTS pg_trgm;"
        fi
        ok "base $DB_NAME créée (propriétaire : $DB_USER, non super-utilisateur)"
    fi
}

restore_data() {
    [[ -n "$RESTORE_DB" ]] || return 0
    [[ -f "$RESTORE_DB" ]] || die "sauvegarde introuvable : $RESTORE_DB"
    [[ $DB_EXISTS -eq 0 ]] || die "la base $DB_NAME existe déjà : restauration refusée pour ne rien écraser."
    log "Restauration de la base depuis $(basename "$RESTORE_DB")"
    # --no-owner / --role : tout appartient au rôle applicatif ; aucun objet super-utilisateur
    $COMPOSE exec -T db pg_restore -U postgres -d "$DB_NAME" --no-owner --role="$DB_USER" \
        --no-privileges --no-comments --exit-on-error < "$RESTORE_DB" || die "échec de pg_restore"
    if [[ -n "$RESTORE_FILES" ]]; then
        [[ -f "$RESTORE_FILES" ]] || die "archive de fichiers introuvable : $RESTORE_FILES"
        log "Restauration des fichiers joints"
        local tmp; tmp=$(mktemp -d)
        tar xzf "$RESTORE_FILES" -C "$tmp"
        local src; src=$(find "$tmp" -mindepth 1 -maxdepth 1 -type d | head -1)
        mkdir -p "$INSTALL_DIR/web-data/filestore/$DB_NAME"
        cp -a "$src"/. "$INSTALL_DIR/web-data/filestore/$DB_NAME/"
        rm -rf "$tmp"
        chown -R 100:101 "$INSTALL_DIR/web-data"
    fi
    # La base restaurée garde ses anciens comptes : on neutralise les clés d'API et sessions
    $COMPOSE exec -T db psql -U postgres -d "$DB_NAME" -q -c "DELETE FROM res_users_apikeys;" || true
    ok "données restaurées (clés d'API de l'ancien serveur révoquées)"
}

odoo_cli() { $COMPOSE run --rm --no-deps -T odoo odoo --config=/etc/odoo/odoo.conf --no-http --stop-after-init "$@" >>"$INSTALL_DIR/install.log" 2>&1 \
    || die "échec d'Odoo, voir $INSTALL_DIR/install.log"; }
odoo_shell() { $COMPOSE run --rm --no-deps -T odoo odoo shell --config=/etc/odoo/odoo.conf --no-http 2>>"$INSTALL_DIR/install.log"; }

install_modules() {
    if [[ $DB_EXISTS -eq 1 || -n "$RESTORE_DB" ]]; then
        log "Mise à jour des modules ($MODULES)"
        odoo_cli -d "$DB_NAME" -u "$MODULES"
    else
        log "Installation d'Odoo et des modules du CRM (quelques minutes)"
        odoo_cli -d "$DB_NAME" -i "$MODULES" --load-language=fr_FR
    fi
    ok "modules à jour"
}

configure_odoo() {
    log "Paramétrage : langue, adresse publique, mot de passe administrateur"
    local base_url
    if [[ -n "$DOMAIN" && $WITH_HTTPS -eq 1 ]]; then base_url="https://$DOMAIN"
    elif [[ -n "$DOMAIN" ]]; then base_url="http://$DOMAIN"
    elif [[ -n "$PUBLIC_IP" && $WITH_SYSTEM -eq 1 ]]; then base_url="https://$PUBLIC_IP"
    else base_url="http://127.0.0.1:$HTTP_PORT"; fi
    odoo_shell <<EOF
ICP = env['ir.config_parameter'].sudo()
ICP.set_param('web.base.url', '$base_url')
ICP.set_param('web.base.url.freeze', 'True')
ICP.set_param('crm_web_form.allowed_origins', '$base_url')
admin = env.ref('base.user_admin')
admin.write({'password': '$ODOO_ADMIN_PASSWORD', 'lang': 'fr_FR', 'tz': 'Africa/Casablanca'})
env.cr.commit()
EOF
    BASE_URL="$base_url"
    ok "adresse publique : $base_url"
}

start_stack() {
    log "Démarrage des services"
    $COMPOSE up -d >/dev/null
    for _ in $(seq 1 40); do
        curl -fs -o /dev/null "http://127.0.0.1:$HTTP_PORT/web/login" && { ok "Odoo répond"; return; }
        sleep 3
    done
    die "Odoo ne répond pas : voir « $COMPOSE logs odoo »."
}

# ------------------------------------------------------------ 5. nginx + TLS
configure_nginx() {
    [[ $WITH_SYSTEM -eq 1 ]] || { warn "nginx non configuré (--skip-system)"; return; }
    if [[ -z "$DOMAIN" && -n "$PUBLIC_IP" ]]; then configure_nginx_ip; return; fi
    [[ -n "$DOMAIN" ]] || { warn "nginx non configuré (ni domaine ni IP)"; return; }
    log "nginx pour $DOMAIN"
    cat > /etc/nginx/conf.d/msf_crm_limits.conf <<'EOF'
limit_req_zone $binary_remote_addr zone=msf_forms:10m rate=10r/m;
map $http_upgrade $connection_upgrade { default upgrade; '' close; }
EOF
    cat > /etc/nginx/sites-available/msf_crm <<EOF
upstream msf_odoo     { server 127.0.0.1:$HTTP_PORT; }
upstream msf_odoo_bus { server 127.0.0.1:$BUS_PORT; }

server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;

    client_max_body_size 64m;
    proxy_read_timeout 720s;
    proxy_send_timeout 720s;
    proxy_set_header Host \$host;
    proxy_set_header X-Real-IP \$remote_addr;
    proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto \$scheme;
    proxy_set_header X-Forwarded-Host \$host;

    add_header X-Content-Type-Options nosniff always;
    add_header Referrer-Policy strict-origin-when-cross-origin always;

    # Gestionnaire de bases : jamais accessible depuis Internet
    location ~ ^/web/database { return 403; }

    # Formulaire public et API : limite de débit
    location ~ ^/(crm_web_form/lead|api/v1/leads)\$ {
        limit_req zone=msf_forms burst=20 nodelay;
        limit_req_status 429;
        proxy_pass http://msf_odoo;
    }

    location /websocket {
        proxy_pass http://msf_odoo_bus;
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$connection_upgrade;
    }

    location / { proxy_pass http://msf_odoo; proxy_redirect off; }

    gzip on;
    gzip_types text/css text/plain application/json application/javascript text/xml;
}
EOF
    ln -sf /etc/nginx/sites-available/msf_crm /etc/nginx/sites-enabled/msf_crm
    rm -f /etc/nginx/sites-enabled/default
    nginx -t >/dev/null 2>&1 || die "configuration nginx invalide (nginx -t)"
    systemctl reload nginx
    if [[ $WITH_HTTPS -eq 1 ]]; then
        [[ -n "$EMAIL" ]] || die "--email est requis pour le certificat HTTPS."
        log "Certificat HTTPS Let's Encrypt"
        certbot --nginx -n --agree-tos -m "$EMAIL" -d "$DOMAIN" --redirect \
            || die "certificat refusé : vérifiez que $DOMAIN pointe vers ce serveur (DNS A) et que le port 80 est ouvert."
        sed -i 's/X-Forwarded-Proto \$scheme/X-Forwarded-Proto https/' /etc/nginx/sites-available/msf_crm
        nginx -t >/dev/null 2>&1 && systemctl reload nginx
        ok "HTTPS actif, renouvellement automatique (certbot.timer)"
    fi
}

# HTTPS sur l'adresse IP, sans nom de domaine : certificat auto-signé (10 ans)
configure_nginx_ip() {
    log "nginx en HTTPS sur l'adresse IP $PUBLIC_IP (certificat auto-signé)"
    mkdir -p /etc/nginx/ssl; chmod 700 /etc/nginx/ssl
    if [[ ! -f /etc/nginx/ssl/msf_crm.crt ]]; then
        openssl req -x509 -nodes -newkey rsa:2048 -sha256 -days 3650 \
            -keyout /etc/nginx/ssl/msf_crm.key -out /etc/nginx/ssl/msf_crm.crt \
            -subj "/CN=$PUBLIC_IP/O=CRM MSF" -addext "subjectAltName=IP:$PUBLIC_IP" >/dev/null 2>&1
        chmod 600 /etc/nginx/ssl/msf_crm.key
    fi
    cat > /etc/nginx/conf.d/msf_crm_limits.conf <<'NGINX_LIMITS'
limit_req_zone $binary_remote_addr zone=msf_forms:10m rate=10r/m;
map $http_upgrade $connection_upgrade { default upgrade; '' close; }
NGINX_LIMITS
    cat > /etc/nginx/sites-available/msf_crm <<NGINX_SITE
upstream msf_odoo     { server 127.0.0.1:$HTTP_PORT; }
upstream msf_odoo_bus { server 127.0.0.1:$BUS_PORT; }

# Tout le trafic HTTP est redirigé vers HTTPS
server {
    listen 80 default_server;
    listen [::]:80 default_server;
    server_name _;
    return 301 https://\$host\$request_uri;
}

server {
    listen 443 ssl default_server;
    listen [::]:443 ssl default_server;
    http2 on;
    server_name $PUBLIC_IP _;

    ssl_certificate     /etc/nginx/ssl/msf_crm.crt;
    ssl_certificate_key /etc/nginx/ssl/msf_crm.key;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_prefer_server_ciphers off;
    ssl_session_cache shared:MSFSSL:10m;
    ssl_session_timeout 1d;

    client_max_body_size 64m;
    proxy_read_timeout 720s;
    proxy_send_timeout 720s;
    proxy_set_header Host \$host;
    proxy_set_header X-Real-IP \$remote_addr;
    proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header X-Forwarded-Host \$host;

    add_header Strict-Transport-Security "max-age=31536000" always;
    add_header X-Content-Type-Options nosniff always;
    add_header Referrer-Policy strict-origin-when-cross-origin always;

    location ~ ^/web/database { return 403; }

    location ~ ^/(crm_web_form/lead|api/v1/leads)\$ {
        limit_req zone=msf_forms burst=20 nodelay;
        limit_req_status 429;
        proxy_pass http://msf_odoo;
    }

    location /websocket {
        proxy_pass http://msf_odoo_bus;
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$connection_upgrade;
    }

    location / { proxy_pass http://msf_odoo; proxy_redirect off; }

    gzip on;
    gzip_types text/css text/plain application/json application/javascript text/xml;
}
NGINX_SITE
    ln -sf /etc/nginx/sites-available/msf_crm /etc/nginx/sites-enabled/msf_crm
    rm -f /etc/nginx/sites-enabled/default
    nginx -t >/dev/null 2>&1 || die "configuration nginx invalide (nginx -t)"
    systemctl reload nginx
    ok "HTTPS actif sur https://$PUBLIC_IP"
    warn "certificat auto-signé : le navigateur affichera une alerte à accepter une fois."
    warn "empreinte SHA-256 à vérifier : $(openssl x509 -in /etc/nginx/ssl/msf_crm.crt -noout -fingerprint -sha256 | cut -d= -f2)"
}

# ---------------------------------------------------------------- 6. sauvegardes
install_backups() {
    log "Sauvegarde quotidienne ($BACKUP_KEEP_DAYS jours) dans $BACKUP_DIR"
    mkdir -p "$BACKUP_DIR"; chmod 700 "$BACKUP_DIR"
    cat > "$INSTALL_DIR/backup.sh" <<EOF
#!/usr/bin/env bash
# Sauvegarde du CRM : base + fichiers joints, contrôle, rotation, copie externe optionnelle
set -euo pipefail
cd "$INSTALL_DIR"
TS=\$(date +%Y%m%d_%H%M)
umask 077
docker compose exec -T db pg_dump -U postgres -Fc "$DB_NAME" > "$BACKUP_DIR/${DB_NAME}_\$TS.dump.tmp"
mv "$BACKUP_DIR/${DB_NAME}_\$TS.dump.tmp" "$BACKUP_DIR/${DB_NAME}_\$TS.dump"
tar czf "$BACKUP_DIR/filestore_\$TS.tgz" -C "$INSTALL_DIR/web-data/filestore" "$DB_NAME" 2>/dev/null || true
docker compose exec -T db pg_restore --list < "$BACKUP_DIR/${DB_NAME}_\$TS.dump" > /dev/null
find "$BACKUP_DIR" -type f -mtime +$BACKUP_KEEP_DAYS -delete
# Copie externe : définir BACKUP_REMOTE (ex. user@serveur:/sauvegardes/crm) dans /etc/default/msf_crm_backup
[[ -f /etc/default/msf_crm_backup ]] && . /etc/default/msf_crm_backup
if [[ -n "\${BACKUP_REMOTE:-}" ]]; then rsync -a --delete "$BACKUP_DIR/" "\$BACKUP_REMOTE/"; fi
echo "\$(date -Is) OK ${DB_NAME}_\$TS.dump"
EOF
    chmod 700 "$INSTALL_DIR/backup.sh"
    if [[ $WITH_SYSTEM -eq 1 ]]; then
        echo "30 2 * * * root $INSTALL_DIR/backup.sh >> /var/log/msf_crm_backup.log 2>&1" > /etc/cron.d/msf_crm_backup
        chmod 644 /etc/cron.d/msf_crm_backup
    fi
    ok "script : $INSTALL_DIR/backup.sh"
}

write_credentials() {
    umask 077
    cat > "$CRED_FILE" <<EOF
CRM MSF — identifiants (installé le $(date -Is))
==============================================================
Adresse du CRM        : ${BASE_URL}
Administrateur        : admin
Mot de passe admin    : $ODOO_ADMIN_PASSWORD
Base de données       : $DB_NAME
Mot de passe maître   : $ODOO_MASTER_PASSWORD
Supervision           : ssh -L 3001:127.0.0.1:3001 <serveur>, puis http://127.0.0.1:3001
Sauvegardes           : $BACKUP_DIR (chaque nuit à 2h30)
Secrets techniques    : $ENV_FILE

À faire : changer le mot de passe admin à la première connexion,
activer la double authentification (Préférences > Sécurité du compte),
puis conserver ce fichier hors du serveur et le supprimer.
EOF
    umask 022
}

# -------------------------------------------------------------- commandes
cmd_install() {
    require_root
    [[ -n "$DOMAIN" || -n "$PUBLIC_IP" || $WITH_SYSTEM -eq 0 ]] \
        || die "indiquez --domain crm.exemple.ma, ou --ip <adresse IP publique> si vous n'avez pas de domaine."
    if [[ -n "$PUBLIC_IP" ]]; then
        [[ "$PUBLIC_IP" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || die "--ip attend une adresse IPv4 (ex. 203.0.113.10)."
    fi
    install_system
    fetch_code
    write_config
    prepare_database
    restore_data
    install_modules
    configure_odoo
    start_stack
    configure_nginx
    install_backups
    write_credentials
    echo
    ok "CRM installé : $BASE_URL"
    ok "identifiants : $CRED_FILE (lisible par root uniquement)"
}

cmd_update() {
    require_root
    [[ -f "$ENV_FILE" ]] || die "aucune installation dans $INSTALL_DIR."
    set -a; . "$ENV_FILE"; set +a
    "$INSTALL_DIR/backup.sh" >/dev/null && ok "sauvegarde faite avant mise à jour"
    fetch_code
    log "Mise à jour des modules"
    $COMPOSE stop odoo >/dev/null
    odoo_cli -d "$DB_NAME" -u "$MODULES"
    $COMPOSE up -d >/dev/null
    ok "mise à jour terminée"
}

cmd_backup() { require_root; "$INSTALL_DIR/backup.sh"; }

cmd_api_key() {
    require_root
    local name="${1:-Intégration}"
    set -a; . "$ENV_FILE"; set +a
    log "Clé d'API « $name » (valable 1 an, portée crm_lead_api)"
    odoo_shell <<EOF | grep '^KEY ' | sed 's/^KEY /Clé : /'
import datetime
u = env.ref('crm_lead_api.user_lead_api')
k = env['res.users.apikeys'].with_user(u).sudo()._generate('crm_lead_api', """$name""", datetime.datetime.now() + datetime.timedelta(days=365))
env.cr.commit()
print('KEY', k)
EOF
    warn "transmettez cette clé par un canal privé ; elle n'est plus affichable ensuite."
}

cmd_status() {
    $COMPOSE ps
    curl -fs -o /dev/null -w "Odoo local : HTTP %{http_code}\n" "http://127.0.0.1:${HTTP_PORT}/web/login" || true
}

# ------------------------------------------------------------------ entrée
[[ $# -ge 1 ]] || usage 1
CMD="$1"; shift
case "$CMD" in
    install) parse_args "$@"; paths; cmd_install ;;
    update)  parse_args "$@"; paths; cmd_update ;;
    backup)  parse_args "$@"; paths; cmd_backup ;;
    api-key) NAME="${1:-}"; [[ $# -gt 0 ]] && shift; parse_args "$@"; paths; cmd_api_key "$NAME" ;;
    status)  parse_args "$@"; paths; [[ -f "$ENV_FILE" ]] && { set -a; . "$ENV_FILE"; set +a; }; cmd_status ;;
    -h|--help|help) usage 0 ;;
    *) die "commande inconnue : $CMD (install, update, backup, api-key, status)" ;;
esac
