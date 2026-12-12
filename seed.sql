-- =====================================================================
--  Демонстрационные данные для ЛР №1.
--  Скрипт можно запускать повторно: конфликтующие строки пропускаются.
-- =====================================================================

SET search_path TO ddos_lab;

INSERT INTO datasets
    (name, source, attack_types, records_count, size_gb, collected_on, is_public)
VALUES
    ('CIC-IDS2017',
     'https://www.unb.ca/cic/datasets/ids-2017.html',
     '{SYN_FLOOD,UDP_FLOOD,HTTP_FLOOD}'::ddos_lab.attack_type[],
     2827876, 1.20, DATE '2017-07-07', TRUE),
    ('CIC-DDoS2019',
     'https://www.unb.ca/cic/datasets/ddos-2019.html',
     '{DNS_AMPLIFICATION,SYN_FLOOD,UDP_FLOOD}'::ddos_lab.attack_type[],
     11267193, 5.60, DATE '2019-12-05', TRUE),
    ('UNSW-NB15',
     'https://research.unsw.edu.au/projects/unsw-nb15-dataset',
     '{MIXED,SLOWLORIS}'::ddos_lab.attack_type[],
     2540044, 0.85, DATE '2015-11-20', TRUE)
ON CONFLICT (name) DO NOTHING;

INSERT INTO models
    (name, version, family, features, params_count, is_active)
VALUES
    ('RF-Baseline', '1.0.0', 'RANDOM_FOREST',
     ARRAY['flow_duration', 'packet_size', 'syn_flag_ratio'],
     250000, TRUE),
    ('XGB-Tuned', '2.1.0', 'XGBOOST',
     ARRAY['flow_duration', 'bytes_per_sec', 'packet_size'],
     1830000, TRUE),
    ('CNN-FlowNet', '1.3.0', 'CNN',
     ARRAY['packet_len_seq', 'inter_arrival_time'],
     4100000, TRUE)
ON CONFLICT (name, version) DO NOTHING;

INSERT INTO experiments
    (title, attack, dataset_id, model_id, researcher,
     started_at, tags, is_active, notes)
VALUES
    ('Базовый Random Forest на CIC-IDS2017',
     'SYN_FLOOD',
     (SELECT dataset_id FROM datasets WHERE name = 'CIC-IDS2017'),
     (SELECT model_id FROM models WHERE name = 'RF-Baseline' AND version = '1.0.0'),
     'А. Т. Юмагулов',
     TIMESTAMPTZ '2026-10-12 09:40:00+05',
     ARRAY['baseline', 'rf', 'tcp'],
     TRUE,
     'Опорный эксперимент: проверяем, что подготовка данных корректна.'),
    ('CNN на CIC-DDoS2019: DNS-амплификация',
     'DNS_AMPLIFICATION',
     (SELECT dataset_id FROM datasets WHERE name = 'CIC-DDoS2019'),
     (SELECT model_id FROM models WHERE name = 'CNN-FlowNet' AND version = '1.3.0'),
     'А. Т. Юмагулов',
     TIMESTAMPTZ '2026-11-03 14:15:00+05',
     ARRAY['cnn', 'dns', 'deep-learning'],
     TRUE,
     'Свёрточная сеть по последовательностям длин пакетов.'),
    ('XGBoost на UNSW-NB15',
     'MIXED',
     (SELECT dataset_id FROM datasets WHERE name = 'UNSW-NB15'),
     (SELECT model_id FROM models WHERE name = 'XGB-Tuned' AND version = '2.1.0'),
     'А. Т. Юмагулов',
     TIMESTAMPTZ '2026-11-21 11:00:00+05',
     ARRAY['xgboost', 'mixed', 'unsw'],
     TRUE,
     'Смешанный трафик: проверка устойчивости бустинга.')
ON CONFLICT (title) DO NOTHING;

-- Запуски обучения. INSERT ... SELECT позволяет не знать заранее id.
INSERT INTO runs
    (experiment_id, run_no, status, started_at, finished_at,
     learning_rate, epochs, precision_score, recall_score, f1_score,
     roc_auc, latency_ms, gpu_used)
SELECT e.experiment_id, v.run_no, v.status, v.started_at, v.finished_at,
       v.learning_rate, v.epochs, v.precision_score, v.recall_score,
       v.f1_score, v.roc_auc, v.latency_ms, v.gpu_used
FROM (VALUES
    ('Базовый Random Forest на CIC-IDS2017', 1, 'SUCCESS'::ddos_lab.run_status,
     TIMESTAMPTZ '2026-10-12 09:45:00+05', TIMESTAMPTZ '2026-10-12 10:12:00+05',
     0.01000::NUMERIC, 120::SMALLINT, 0.9180::NUMERIC, 0.9450::NUMERIC, 0.9312::NUMERIC,
     0.9765::NUMERIC, 12, FALSE),
    ('Базовый Random Forest на CIC-IDS2017', 2, 'SUCCESS'::ddos_lab.run_status,
     TIMESTAMPTZ '2026-10-12 10:30:00+05', TIMESTAMPTZ '2026-10-12 11:05:00+05',
     0.00500::NUMERIC, 200::SMALLINT, 0.9260::NUMERIC, 0.9645::NUMERIC, 0.9448::NUMERIC,
     0.9811::NUMERIC, 11, FALSE),
    ('CNN на CIC-DDoS2019: DNS-амплификация', 1, 'SUCCESS'::ddos_lab.run_status,
     TIMESTAMPTZ '2026-11-03 14:20:00+05', TIMESTAMPTZ '2026-11-03 17:48:00+05',
     0.00050::NUMERIC, 40::SMALLINT, 0.8790::NUMERIC, 0.9265::NUMERIC, 0.9021::NUMERIC,
     0.9530::NUMERIC, 38, TRUE),
    ('CNN на CIC-DDoS2019: DNS-амплификация', 2, 'FAILED'::ddos_lab.run_status,
     TIMESTAMPTZ '2026-11-04 09:00:00+05', TIMESTAMPTZ '2026-11-04 09:26:00+05',
     0.00100::NUMERIC, 60::SMALLINT, NULL, NULL, NULL,
     NULL, NULL, TRUE),
    ('XGBoost на UNSW-NB15', 1, 'SUCCESS'::ddos_lab.run_status,
     TIMESTAMPTZ '2026-11-21 11:05:00+05', TIMESTAMPTZ '2026-11-21 11:22:00+05',
     0.05000::NUMERIC, 300::SMALLINT, 0.8610::NUMERIC, 0.9155::NUMERIC, 0.8875::NUMERIC,
     0.9410::NUMERIC, 7, FALSE)
) AS v (experiment_title, run_no, status, started_at, finished_at,
        learning_rate, epochs, precision_score, recall_score, f1_score,
        roc_auc, latency_ms, gpu_used)
JOIN experiments e ON e.title = v.experiment_title
ON CONFLICT (experiment_id, run_no) DO NOTHING;
