-- =====================================================================
--  Лабораторная работа №1. PostgreSQL + PySide6
--  Предметная область: платформа экспериментов по обнаружению DDoS-атак.
--
--  Скрипт создаёт схему ddos_lab заново, поэтому все объекты этой схемы
--  (таблицы, типы, индексы) удаляются вместе с данными.
-- =====================================================================

DROP SCHEMA IF EXISTS ddos_lab CASCADE;
CREATE SCHEMA ddos_lab;

-- ---------------------------------------------------------------------
-- 1. Пользовательские типы (ENUM)
-- ---------------------------------------------------------------------

-- Класс DDoS-атаки, на который настроен эксперимент
CREATE TYPE ddos_lab.attack_type AS ENUM (
    'SYN_FLOOD',
    'UDP_FLOOD',
    'HTTP_FLOOD',
    'DNS_AMPLIFICATION',
    'SLOWLORIS',
    'MIXED'
);

-- Семейство ML-модели детектора
CREATE TYPE ddos_lab.model_family AS ENUM (
    'RANDOM_FOREST',
    'XGBOOST',
    'CNN',
    'LSTM',
    'AUTOENCODER',
    'ISOLATION_FOREST'
);

-- Статус запуска обучения
CREATE TYPE ddos_lab.run_status AS ENUM (
    'QUEUED',
    'RUNNING',
    'SUCCESS',
    'FAILED',
    'CANCELLED'
);

-- ---------------------------------------------------------------------
-- 2. Датасеты сетевого трафика
-- ---------------------------------------------------------------------
CREATE TABLE ddos_lab.datasets (
    dataset_id    SERIAL          CONSTRAINT pk_datasets PRIMARY KEY,
    name          VARCHAR(100)    NOT NULL CONSTRAINT uq_datasets_name UNIQUE,
    source        TEXT,
    -- МАССИВ значений ENUM: какие атаки размечены в датасете
    attack_types  ddos_lab.attack_type[] NOT NULL
                  CONSTRAINT chk_datasets_attack_types CHECK (cardinality(attack_types) > 0),
    records_count BIGINT          NOT NULL
                  CONSTRAINT chk_datasets_records CHECK (records_count > 0),
    size_gb       NUMERIC(8, 2)
                  CONSTRAINT chk_datasets_size CHECK (size_gb IS NULL OR size_gb > 0),
    collected_on  DATE            NOT NULL
                  CONSTRAINT chk_datasets_date CHECK (collected_on >= DATE '2000-01-01'),
    is_public     BOOLEAN         NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMPTZ     NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------
-- 3. Версии ML-моделей
-- ---------------------------------------------------------------------
CREATE TABLE ddos_lab.models (
    model_id     SERIAL         CONSTRAINT pk_models PRIMARY KEY,
    name         VARCHAR(100)   NOT NULL,
    version      VARCHAR(20)    NOT NULL
                 CONSTRAINT chk_models_version CHECK (version ~ '^[0-9]+\.[0-9]+\.[0-9]+$'),
    family       ddos_lab.model_family NOT NULL,
    -- МАССИВ текстовых признаков, которые подаются модели на вход
    features     TEXT[]         NOT NULL DEFAULT '{}'
                 CONSTRAINT chk_models_features CHECK (cardinality(features) > 0),
    params_count BIGINT
                 CONSTRAINT chk_models_params CHECK (params_count IS NULL OR params_count > 0),
    is_active    BOOLEAN        NOT NULL DEFAULT TRUE,
    created_at   TIMESTAMPTZ    NOT NULL DEFAULT now(),
    CONSTRAINT uq_models_name_version UNIQUE (name, version)
);

-- ---------------------------------------------------------------------
-- 4. Эксперименты: модель × датасет × тип атаки
-- ---------------------------------------------------------------------
CREATE TABLE ddos_lab.experiments (
    experiment_id SERIAL        CONSTRAINT pk_experiments PRIMARY KEY,
    title         VARCHAR(150)  NOT NULL CONSTRAINT uq_experiments_title UNIQUE,
    attack        ddos_lab.attack_type NOT NULL,
    dataset_id    INTEGER       NOT NULL
                  CONSTRAINT fk_experiments_dataset
                  REFERENCES ddos_lab.datasets (dataset_id)
                  ON DELETE RESTRICT      -- используемый датасет удалить нельзя
                  ON UPDATE CASCADE,
    model_id      INTEGER
                  CONSTRAINT fk_experiments_model
                  REFERENCES ddos_lab.models (model_id)
                  ON DELETE SET NULL      -- удалили модель — эксперимент остаётся без неё
                  ON UPDATE CASCADE,
    researcher    VARCHAR(100)  NOT NULL
                  CONSTRAINT chk_experiments_researcher
                  CHECK (length(btrim(researcher)) > 0),
    started_at    TIMESTAMPTZ   NOT NULL DEFAULT now(),
    -- МАССИВ тегов эксперимента
    tags          TEXT[]        NOT NULL DEFAULT '{}',
    is_active     BOOLEAN       NOT NULL DEFAULT TRUE,
    notes         TEXT
);

-- ---------------------------------------------------------------------
-- 5. Запуски обучения с метриками качества
-- ---------------------------------------------------------------------
CREATE TABLE ddos_lab.runs (
    run_id          SERIAL      CONSTRAINT pk_runs PRIMARY KEY,
    experiment_id   INTEGER     NOT NULL
                    CONSTRAINT fk_runs_experiment
                    REFERENCES ddos_lab.experiments (experiment_id)
                    ON DELETE CASCADE       -- удалили эксперимент — удалились запуски
                    ON UPDATE CASCADE,
    run_no          INTEGER     NOT NULL
                    CONSTRAINT chk_runs_no CHECK (run_no > 0),
    status          ddos_lab.run_status NOT NULL DEFAULT 'QUEUED',
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at     TIMESTAMPTZ,
    learning_rate   NUMERIC(6, 5)
                    CONSTRAINT chk_runs_learning_rate
                    CHECK (learning_rate > 0 AND learning_rate <= 1),
    epochs          SMALLINT
                    CONSTRAINT chk_runs_epochs CHECK (epochs BETWEEN 1 AND 1000),
    precision_score NUMERIC(5, 4)
                    CONSTRAINT chk_runs_precision CHECK (precision_score BETWEEN 0 AND 1),
    recall_score    NUMERIC(5, 4)
                    CONSTRAINT chk_runs_recall CHECK (recall_score BETWEEN 0 AND 1),
    f1_score        NUMERIC(5, 4)
                    CONSTRAINT chk_runs_f1 CHECK (f1_score BETWEEN 0 AND 1),
    roc_auc         NUMERIC(5, 4)
                    CONSTRAINT chk_runs_roc_auc CHECK (roc_auc BETWEEN 0 AND 1),
    latency_ms      INTEGER
                    CONSTRAINT chk_runs_latency CHECK (latency_ms >= 0),
    gpu_used        BOOLEAN     NOT NULL DEFAULT FALSE,
    CONSTRAINT uq_runs_experiment_no UNIQUE (experiment_id, run_no),
    CONSTRAINT chk_runs_time_order CHECK (finished_at IS NULL OR finished_at >= started_at),
    -- успешный запуск обязан иметь время окончания
    CONSTRAINT chk_runs_success_finished
        CHECK (status <> 'SUCCESS' OR finished_at IS NOT NULL)
);

-- Индексы под фильтры окна «Показать данные»
CREATE INDEX idx_experiments_attack  ON ddos_lab.experiments (attack);
CREATE INDEX idx_experiments_dataset ON ddos_lab.experiments (dataset_id);
CREATE INDEX idx_runs_experiment     ON ddos_lab.runs (experiment_id);
CREATE INDEX idx_runs_started_at     ON ddos_lab.runs (started_at);
