-- =============================================================================
-- 136 — Names of the modules in the languages of the portal
-- Idempotent. Catalogue metadata only: fills the missing languages of
-- metadata.label_i18n. A translation already stored is never overwritten, and a
-- row that lacks nothing is not touched. Modules absent from the catalogue are
-- skipped. Product names (DataHub, Odoo ERP, FaST…) are not listed.
-- English is listed only where the current name is not an English one: without it
-- the portal shows marketplace_modules.label, the name in use today.
--
-- A publish keeps the stored names unless the module declares its own in
-- navigation.label, which then replaces them all.
--
-- Run as nkz_core or a superuser.
--
-- Rollback: remove, for the ids below, each language whose text is still the one
-- written here; the portal falls back to marketplace_modules.label.
-- =============================================================================

BEGIN;

CREATE TEMP TABLE module_names_136 (id text PRIMARY KEY, names jsonb NOT NULL) ON COMMIT DROP;

INSERT INTO module_names_136 (id, names) VALUES
    ('agent', $${"eu": "Txat bidezko laguntzailea", "fr": "Assistant par chat", "ca": "Assistent per xat", "pt": "Assistente por chat"}$$::jsonb),
    ('agrienergy', $${"es": "Energía y seguidores solares", "eu": "Energia eta eguzki-jarraitzaileak", "fr": "Énergie et suiveurs solaires", "ca": "Energia i seguidors solars", "pt": "Energia e seguidores solares"}$$::jsonb),
    ('backup', $${"es": "Copias de seguridad", "eu": "Segurtasun-kopiak", "fr": "Sauvegardes", "ca": "Còpies de seguretat", "pt": "Cópias de segurança"}$$::jsonb),
    ('biorefinery', $${"es": "Biorrefinería", "eu": "Biofindegia", "fr": "Bioraffinerie", "ca": "Biorefineria", "pt": "Biorrefinaria"}$$::jsonb),
    ('carbon', $${"es": "Carbono", "eu": "Karbonoa", "fr": "Carbone", "ca": "Carboni", "pt": "Carbono"}$$::jsonb),
    ('catastro-spain', $${"es": "Catastro España", "en": "Spanish cadastre", "eu": "Espainiako katastroa", "fr": "Cadastre espagnol", "ca": "Cadastre d'Espanya", "pt": "Cadastro espanhol"}$$::jsonb),
    ('connectivity', $${"es": "Conectividad", "eu": "Konektibitatea", "fr": "Connectivité", "ca": "Connectivitat", "pt": "Conectividade"}$$::jsonb),
    ('crop-health', $${"es": "Salud del cultivo", "eu": "Laborearen osasuna", "fr": "Santé des cultures", "ca": "Salut del cultiu", "pt": "Saúde da cultura"}$$::jsonb),
    ('cue', $${"es": "Cuaderno de Campo (CUE)", "en": "Farm logbook (CUE)", "eu": "Landa-koadernoa (CUE)", "fr": "Cahier de culture (CUE)", "ca": "Quadern de camp (CUE)", "pt": "Caderno de campo (CUE)"}$$::jsonb),
    ('entities', $${"es": "Elementos", "eu": "Elementuak", "fr": "Éléments", "ca": "Elements", "pt": "Elementos"}$$::jsonb),
    ('field-operations', $${"es": "Operaciones de Campo", "en": "Field operations", "eu": "Landa-lanak", "fr": "Opérations au champ", "ca": "Operacions de camp", "pt": "Operações de campo"}$$::jsonb),
    ('greenhouse-dt', $${"es": "Gemelo digital de invernadero", "eu": "Negutegiaren biki digitala", "fr": "Jumeau numérique de serre", "ca": "Bessó digital d'hivernacle", "pt": "Gémeo digital de estufa"}$$::jsonb),
    ('hydrology', $${"es": "Hidrología", "en": "Hydrology", "eu": "Hidrologia", "fr": "Hydrologie", "ca": "Hidrologia", "pt": "Hidrologia"}$$::jsonb),
    ('intelligence', $${"es": "Análisis y predicción", "eu": "Analisia eta iragarpena", "fr": "Analyse et prédiction", "ca": "Anàlisi i predicció", "pt": "Análise e previsão"}$$::jsonb),
    ('lidar', $${"es": "Nube de puntos LiDAR", "eu": "LiDAR puntu-hodeia", "fr": "Nuage de points LiDAR", "ca": "Núvol de punts LiDAR", "pt": "Nuvem de pontos LiDAR"}$$::jsonb),
    ('mobile-api', $${"es": "API móvil", "eu": "API mugikorra", "fr": "API mobile", "ca": "API mòbil", "pt": "API móvel"}$$::jsonb),
    ('nkz-module-eu-elevation', $${"es": "Relieve del terreno (UE)", "eu": "Lurraren erliebea (EB)", "fr": "Relief du terrain (UE)", "ca": "Relleu del terreny (UE)", "pt": "Relevo do terreno (UE)"}$$::jsonb),
    ('nkz-module-gis-routing', $${"es": "Rutas de trabajo", "eu": "Lan-ibilbideak", "fr": "Itinéraires de travail", "ca": "Rutes de treball", "pt": "Rotas de trabalho"}$$::jsonb),
    ('notifications', $${"es": "Notificaciones", "eu": "Jakinarazpenak", "fr": "Notifications", "ca": "Notificacions", "pt": "Notificações"}$$::jsonb),
    ('parcels', $${"es": "Parcelas", "eu": "Lursailak", "fr": "Parcelles", "ca": "Parceles", "pt": "Parcelas"}$$::jsonb),
    ('predictions', $${"es": "Predicciones", "eu": "Iragarpenak", "fr": "Prédictions", "ca": "Prediccions", "pt": "Previsões"}$$::jsonb),
    ('risk', $${"es": "Riesgos", "eu": "Arriskuak", "fr": "Risques", "ca": "Riscos", "pt": "Riscos"}$$::jsonb),
    ('robotics', $${"es": "Robótica", "eu": "Robotika", "fr": "Robotique", "ca": "Robòtica", "pt": "Robótica"}$$::jsonb),
    ('sensors', $${"es": "Sensores", "eu": "Sentsoreak", "fr": "Capteurs", "ca": "Sensors", "pt": "Sensores"}$$::jsonb),
    ('simulation', $${"es": "Simulación", "eu": "Simulazioa", "fr": "Simulation", "ca": "Simulació", "pt": "Simulação"}$$::jsonb),
    ('soil', $${"eu": "Lurzorua", "fr": "Sol", "ca": "Sòl", "pt": "Solo"}$$::jsonb),
    ('vegetation-prime', $${"es": "Vegetación", "eu": "Landaredia", "fr": "Végétation", "ca": "Vegetació", "pt": "Vegetação"}$$::jsonb),
    ('vpn', $${"es": "Gestión de dispositivos", "eu": "Gailuen kudeaketa", "fr": "Gestion des appareils", "ca": "Gestió de dispositius", "pt": "Gestão de dispositivos"}$$::jsonb),
    ('weather', $${"es": "Meteorología", "eu": "Eguraldia", "fr": "Météo", "ca": "Meteorologia", "pt": "Meteorologia"}$$::jsonb),
    ('weather-map', $${"es": "Mapa meteorológico", "eu": "Eguraldi-mapa", "fr": "Carte météo", "ca": "Mapa meteorològic", "pt": "Mapa meteorológico"}$$::jsonb),
    ('zulip', $${"es": "Comunicaciones", "eu": "Komunikazioak", "fr": "Communications", "ca": "Comunicacions", "pt": "Comunicações"}$$::jsonb);

-- Names kept: the stored non-blank ones, over those listed here.
UPDATE marketplace_modules m
SET metadata = COALESCE(m.metadata, '{}'::jsonb) || jsonb_build_object('label_i18n', w.wanted)
FROM (
    SELECT c.id, n.names || COALESCE((
        SELECT jsonb_object_agg(s.key, s.value)
        FROM jsonb_each(CASE WHEN jsonb_typeof(c.metadata->'label_i18n') = 'object'
                             THEN c.metadata->'label_i18n' ELSE '{}'::jsonb END) s
        WHERE jsonb_typeof(s.value) = 'string' AND btrim(s.value #>> '{}') <> ''
    ), '{}'::jsonb) AS wanted
    FROM marketplace_modules c JOIN module_names_136 n ON n.id = c.id
) w
WHERE w.id = m.id
  AND m.metadata->'label_i18n' IS DISTINCT FROM w.wanted;

-- A role that cannot see or write the rows would change nothing in silence.
DO $$
DECLARE
    missing text;
BEGIN
    IF row_security_active('marketplace_modules') THEN
        RAISE EXCEPTION '136: row security hides marketplace_modules from role %', current_user;
    END IF;
    SELECT string_agg(m.id, ', ') INTO missing
    FROM marketplace_modules m JOIN module_names_136 n ON n.id = m.id
    WHERE NOT COALESCE((m.metadata->'label_i18n') ?& ARRAY(SELECT jsonb_object_keys(n.names)), false);
    IF missing IS NOT NULL THEN
        RAISE EXCEPTION '136: names still missing for %', missing;
    END IF;
END $$;

COMMIT;
