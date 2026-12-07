#!/usr/bin/env bash
# Щодобове резервне копіювання PostgreSQL 16 та файлового сховища чеків (розділ 1.8)
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-./backups}"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
mkdir -p "$BACKUP_DIR"

echo "[1/2] Створення SQL-дампу PostgreSQL..."
docker compose exec -T postgres pg_dump -U app -d accounting | gzip > "${BACKUP_DIR}/accounting_${TIMESTAMP}.sql.gz"

echo "[2/2] Архівація скан-копій чеків..."
docker compose exec -T gateway tar -czf - -C /storage receipts > "${BACKUP_DIR}/receipts_${TIMESTAMP}.tar.gz"

echo "Резервну копію успішно збережено у ${BACKUP_DIR}/"
