"""Параметры подключения к PostgreSQL и общие константы приложения.

Значения по умолчанию можно изменить прямо здесь или задать переменными
окружения DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD.
"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
SCHEMA_FILE = BASE_DIR / "schema.sql"
SEED_FILE = BASE_DIR / "seed.sql"
LOG_DIR = BASE_DIR / "logs"
LOG_FILE = LOG_DIR / "app.log"

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": int(os.getenv("DB_PORT", "5432")),
    "dbname": os.getenv("DB_NAME", "ddos_lab"),
    "user": os.getenv("DB_USER", "postgres"),
    "password": os.getenv("DB_PASSWORD", "postgres"),
    "connect_timeout": 5,
    "client_encoding": "UTF8",
    "application_name": "ddos_lab_lr1",
}

# Значения ENUM из schema.sql — используются для выпадающих списков.
# Порядок и написание должны совпадать со значениями в базе.
ATTACK_TYPES = (
    "SYN_FLOOD",
    "UDP_FLOOD",
    "HTTP_FLOOD",
    "DNS_AMPLIFICATION",
    "SLOWLORIS",
    "MIXED",
)

MODEL_FAMILIES = (
    "RANDOM_FOREST",
    "XGBOOST",
    "CNN",
    "LSTM",
    "AUTOENCODER",
    "ISOLATION_FOREST",
)

RUN_STATUSES = ("QUEUED", "RUNNING", "SUCCESS", "FAILED", "CANCELLED")

# Человекочитаемые названия для интерфейса и журнала
ATTACK_TITLES = {
    "SYN_FLOOD": "SYN-флуд",
    "UDP_FLOOD": "UDP-флуд",
    "HTTP_FLOOD": "HTTP-флуд",
    "DNS_AMPLIFICATION": "DNS-амплификация",
    "SLOWLORIS": "Slowloris",
    "MIXED": "Смешанная атака",
}

STATUS_TITLES = {
    "QUEUED": "В очереди",
    "RUNNING": "Выполняется",
    "SUCCESS": "Успешно",
    "FAILED": "Ошибка",
    "CANCELLED": "Отменён",
}

FAMILY_TITLES = {
    "RANDOM_FOREST": "Random Forest",
    "XGBOOST": "XGBoost",
    "CNN": "Свёрточная сеть (CNN)",
    "LSTM": "LSTM",
    "AUTOENCODER": "Автоэнкодер",
    "ISOLATION_FOREST": "Isolation Forest",
}
