#!/bin/bash
# Sauvegarde quotidienne du CRM (base crm + fichiers joints), conservation 30 jours.
set -euo pipefail
DEST=/opt/backups/crm
TS=$(date +%Y%m%d_%H%M)
umask 077
docker exec odoo19_db bash -c 'pg_dump -U "$POSTGRES_USER" -Fc crm' > "$DEST/crm_$TS.dump.tmp"
mv "$DEST/crm_$TS.dump.tmp" "$DEST/crm_$TS.dump"
tar czf "$DEST/filestore_$TS.tgz.tmp" -C /opt/odoo19/web-data/filestore crm
mv "$DEST/filestore_$TS.tgz.tmp" "$DEST/filestore_$TS.tgz"
# Contrôle : la sauvegarde doit être lisible par pg_restore
docker exec -i odoo19_db pg_restore --list < "$DEST/crm_$TS.dump" > /dev/null
find "$DEST" -name 'crm_*.dump' -mtime +30 -delete
find "$DEST" -name 'filestore_*.tgz' -mtime +30 -delete
echo "$(date -Is) OK crm_$TS.dump $(du -h "$DEST/crm_$TS.dump" | cut -f1) filestore_$TS.tgz $(du -h "$DEST/filestore_$TS.tgz" | cut -f1)"
