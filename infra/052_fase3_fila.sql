-- DMZ: Fase 3 de la fila de uva.
--
--   1. Censo de viñedos. La bodega baja de Oracle un Excel con el CUIT, el número de viñedo y
--      los kilos máximos que el INV le permite a cada viñedo. Gestión lo sube (con mapeo de
--      columnas y vista previa) y la base reemplaza el censo de esa temporada
--      (fila.reemplazar_censo). Cada oferta, del bot o de la bodega, lleva su viñedo.
--   2. Límite del INV. Gestión suma lo ofrecido y lo ingresado de cada viñedo y lo compara con
--      el censo más la tolerancia de fila.parametro_fila. Pasarse SÓLO se avisa: no se bloquea.
--   3. Número de orden. El productor pide su número en el bot para un turno asignado: es su
--      lugar en la fila (fila.numero_orden), vale las horas de la ventana (24 por defecto,
--      corridas o hasta el fin del día del turno) y la guardia lo toma al confirmar el camión.
--      El número del día (numero_dia, al llegar) sigue igual.
--   4. °Brix: Báscula lo carga en Gestión cuando llega el camión (fila.viaje.brix). El
--      comprobante de descarga y los reportes lo leen de consulta.brix_descarga.
--   5. Orgánica por orden de compra: las órdenes de compra (de Oracle o de un Excel) cuya
--      descripción tiene una palabra de fila.parametro_fila.palabras_organica dejan al productor
--      como orgánico de la temporada (fila.productor_organico). Cupo de kilos orgánicos por
--      planta (fila.parametro_planta) y aviso a Báscula al llegar (fila.cupo_organica). Las
--      plantas que reciben orgánica siguen siendo fila.parametro_organica.recibe_organica.
--   6. Lagares y destino: cada planta tiene sus lagares (finca propia o terceros, vino, mosto o
--      ambos). La bodega fija la planta y el destino de cada oferta o turno; la guardia llama
--      para un lagar y sólo entran los camiones que van a ese lagar.
--
-- Sólo la DMZ: Suite no cambia. Se aplica con el rol administrador ANTES de instalar la
-- versión nueva (el código anterior sigue andando con esto aplicado: las funciones que cambian
-- de firma aceptan los llamados de antes). Transaccional e idempotente.

BEGIN;

-- ==========================================================================================
-- Parámetros
-- ==========================================================================================

-- Una sola fila, editable desde Gestión → Parámetros → Fila de uva.
CREATE TABLE IF NOT EXISTS fila.parametro_fila (
    id integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    -- % sobre los kilos del censo antes de marcar «exceso INV» (sólo aviso).
    tolerancia_inv integer NOT NULL DEFAULT 0 CHECK (tolerancia_inv BETWEEN 0 AND 100),
    -- Cuánto vale el número de orden que se pide en el bot.
    ventana_orden_horas integer NOT NULL DEFAULT 24 CHECK (ventana_orden_horas BETWEEN 1 AND 168),
    -- horas: corridas desde que se pide. dia: hasta el final del día del turno.
    ventana_orden_modo text NOT NULL DEFAULT 'horas' CHECK (ventana_orden_modo IN ('horas', 'dia')),
    -- Palabras que marcan una orden de compra como orgánica (sin importar mayúsculas ni acentos).
    palabras_organica text[] NOT NULL DEFAULT '{orgánica,organica}'
        CHECK (cardinality(palabras_organica) BETWEEN 1 AND 20),
    -- CUIT de las fincas propias: sus camiones van a los lagares de finca propia.
    cuits_finca_propia text[] NOT NULL DEFAULT '{}' CHECK (cardinality(cuits_finca_propia) <= 50),
    actualizado_por text,
    actualizado_en timestamptz NOT NULL DEFAULT now()
);
INSERT INTO fila.parametro_fila (id) VALUES (1) ON CONFLICT DO NOTHING;

-- Por planta. Sin fila: sin cupo orgánico y los 5 lagares por defecto.
CREATE TABLE IF NOT EXISTS fila.parametro_planta (
    sede text PRIMARY KEY CHECK (sede ~ '^[a-z0-9_-]{2,30}$'),
    cupo_organica_kg bigint CHECK (cupo_organica_kg IS NULL OR cupo_organica_kg BETWEEN 1 AND 10000000000),
    lagares jsonb NOT NULL,
    actualizado_por text NOT NULL,
    actualizado_en timestamptz NOT NULL DEFAULT now()
);

-- 1 finca propia vino, 1 finca propia mosto y 3 de terceros (vino o mosto).
CREATE OR REPLACE FUNCTION fila.lagares_por_defecto() RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = fila, pg_temp AS $$
    SELECT '[{"numero": 1, "origen": "propia", "destino": "vino"},
             {"numero": 2, "origen": "propia", "destino": "mosto"},
             {"numero": 3, "origen": "terceros", "destino": "ambos"},
             {"numero": 4, "origen": "terceros", "destino": "ambos"},
             {"numero": 5, "origen": "terceros", "destino": "ambos"}]'::jsonb;
$$;

CREATE OR REPLACE FUNCTION fila._validar_lagares(p_lagares jsonb) RETURNS void
LANGUAGE plpgsql IMMUTABLE SET search_path = fila, pg_temp AS $$
BEGIN
    IF p_lagares IS NULL OR jsonb_typeof(p_lagares) <> 'array'
       OR jsonb_array_length(p_lagares) NOT BETWEEN 1 AND 30 THEN
        RAISE EXCEPTION 'cada planta tiene que tener entre 1 y 30 lagares' USING ERRCODE = 'P0001';
    END IF;
    IF EXISTS (SELECT 1 FROM jsonb_array_elements(p_lagares) l
                WHERE jsonb_typeof(l) <> 'object'
                   OR jsonb_typeof(l -> 'numero') <> 'number'
                   OR (l ->> 'numero')::numeric NOT BETWEEN 1 AND 99
                   OR (l ->> 'numero')::numeric <> trunc((l ->> 'numero')::numeric)
                   OR COALESCE(l ->> 'origen', '') NOT IN ('propia', 'terceros')
                   OR COALESCE(l ->> 'destino', '') NOT IN ('vino', 'mosto', 'ambos')) THEN
        RAISE EXCEPTION 'cada lagar lleva un número del 1 al 99, si es de finca propia o de terceros y si va a vino, mosto o ambos'
            USING ERRCODE = 'P0001';
    END IF;
    IF (SELECT count(DISTINCT l ->> 'numero') FROM jsonb_array_elements(p_lagares) l)
       <> jsonb_array_length(p_lagares) THEN
        RAISE EXCEPTION 'hay lagares con el mismo número' USING ERRCODE = 'P0001';
    END IF;
END $$;

CREATE OR REPLACE FUNCTION fila.lagares(p_sede text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    SELECT COALESCE((SELECT lagares FROM fila.parametro_planta WHERE sede = p_sede), fila.lagares_por_defecto());
$$;

CREATE OR REPLACE FUNCTION fila.fijar_parametro_fila(
    p_tolerancia integer, p_horas integer, p_modo text, p_palabras text[], p_cuits text[], p_actor text
) RETURNS fila.parametro_fila
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v fila.parametro_fila;
    v_palabras text[];
    v_cuits text[];
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién hace el cambio' USING ERRCODE = 'P0001';
    END IF;
    SELECT array_agg(DISTINCT lower(btrim(x)) ORDER BY lower(btrim(x))) INTO v_palabras
      FROM unnest(p_palabras) x WHERE btrim(x) <> '';
    IF v_palabras IS NULL OR cardinality(v_palabras) > 20
       OR EXISTS (SELECT 1 FROM unnest(v_palabras) x WHERE char_length(x) NOT BETWEEN 3 AND 40) THEN
        RAISE EXCEPTION 'cargá entre 1 y 20 palabras para reconocer la uva orgánica, de 3 a 40 letras cada una'
            USING ERRCODE = 'P0001';
    END IF;
    SELECT COALESCE(array_agg(DISTINCT regexp_replace(x, '\D', '', 'g')), '{}') INTO v_cuits
      FROM unnest(COALESCE(p_cuits, '{}')) x WHERE btrim(x) <> '';
    IF EXISTS (SELECT 1 FROM unnest(v_cuits) x WHERE x !~ '^[0-9]{11}$') OR cardinality(v_cuits) > 50 THEN
        RAISE EXCEPTION 'cada CUIT de finca propia tiene que tener 11 números' USING ERRCODE = 'P0001';
    END IF;
    UPDATE fila.parametro_fila
       SET tolerancia_inv = p_tolerancia, ventana_orden_horas = p_horas, ventana_orden_modo = p_modo,
           palabras_organica = v_palabras, cuits_finca_propia = v_cuits,
           actualizado_por = left(p_actor, 100), actualizado_en = now()
     WHERE id = 1 RETURNING * INTO v;
    INSERT INTO fila.evento (tipo, actor, detalle) VALUES ('parametro_fila', left(p_actor, 100), to_jsonb(v));
    RETURN v;
END $$;

-- Lo de cada planta: si recibe orgánica (la misma marca que usa la sesión orgánica), el cupo de
-- kilos orgánicos y los lagares. Dejar de recibir orgánica cierra la sesión abierta.
CREATE OR REPLACE FUNCTION fila.fijar_parametro_planta(
    p_sede text, p_recibe_organica boolean, p_cupo bigint, p_lagares jsonb, p_actor text
) RETURNS fila.parametro_planta
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v fila.parametro_planta;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién hace el cambio' USING ERRCODE = 'P0001';
    END IF;
    IF p_sede IS NULL OR p_sede !~ '^[a-z0-9_-]{2,30}$' THEN
        RAISE EXCEPTION 'planta inválida' USING ERRCODE = 'P0001';
    END IF;
    IF p_cupo IS NOT NULL AND p_cupo NOT BETWEEN 1 AND 10000000000 THEN
        RAISE EXCEPTION 'el cupo de kilos orgánicos no es válido' USING ERRCODE = 'P0001';
    END IF;
    PERFORM fila._validar_lagares(p_lagares);
    INSERT INTO fila.parametro_planta AS p (sede, cupo_organica_kg, lagares, actualizado_por, actualizado_en)
    VALUES (p_sede, p_cupo, p_lagares, left(p_actor, 100), now())
    ON CONFLICT (sede) DO UPDATE SET cupo_organica_kg = EXCLUDED.cupo_organica_kg, lagares = EXCLUDED.lagares,
        actualizado_por = EXCLUDED.actualizado_por, actualizado_en = now()
    RETURNING * INTO v;
    INSERT INTO fila.parametro_organica AS o (sede, recibe_organica, actualizado_por)
    VALUES (p_sede, COALESCE(p_recibe_organica, false), left(p_actor, 100))
    ON CONFLICT (sede) DO UPDATE SET recibe_organica = EXCLUDED.recibe_organica,
        actualizado_por = EXCLUDED.actualizado_por, actualizado_en = now()
     WHERE o.recibe_organica IS DISTINCT FROM EXCLUDED.recibe_organica;
    IF NOT COALESCE(p_recibe_organica, false) THEN
        UPDATE fila.sesion_organica
           SET cerrada_en = now(), cerrada_por = left(p_actor, 100), cerrada_desde = 'parametro'
         WHERE sede = p_sede AND cerrada_en IS NULL;
    END IF;
    INSERT INTO fila.evento (tipo, actor, detalle)
    VALUES ('parametro_planta', left(p_actor, 100),
            to_jsonb(v) || jsonb_build_object('recibe_organica', COALESCE(p_recibe_organica, false)));
    RETURN v;
END $$;


-- ==========================================================================================
-- 1. Censo de viñedos
-- ==========================================================================================

CREATE TABLE IF NOT EXISTS fila.censo_vinedo (
    id bigserial PRIMARY KEY,
    temporada integer NOT NULL CHECK (temporada BETWEEN 2000 AND 2100),
    clientecuit text NOT NULL CHECK (clientecuit ~ '^[0-9]{11}$'),
    razonsocial text CHECK (razonsocial IS NULL OR char_length(razonsocial) <= 200),
    vinedo text NOT NULL CHECK (char_length(vinedo) BETWEEN 1 AND 30),
    kg_maximo bigint NOT NULL CHECK (kg_maximo BETWEEN 0 AND 100000000),
    archivo text CHECK (archivo IS NULL OR char_length(archivo) <= 200),
    cargado_por text NOT NULL,
    cargado_en timestamptz NOT NULL DEFAULT now(),
    UNIQUE (temporada, clientecuit, vinedo)
);
CREATE INDEX IF NOT EXISTS ix_censo_vinedo_cuit ON fila.censo_vinedo (clientecuit, temporada);

-- El número de viñedo como se compara: sin espacios, puntos ni guiones, en mayúsculas y sin
-- ceros adelante («0-123» y «123» son el mismo viñedo).
CREATE OR REPLACE FUNCTION fila._vinedo_normal(p_texto text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = fila, pg_temp AS $$
    SELECT CASE WHEN x = '' THEN NULL
                ELSE COALESCE(NULLIF(ltrim(x, '0'), ''), '0') END
      FROM (SELECT upper(regexp_replace(COALESCE(p_texto, ''), '[^0-9A-Za-z]', '', 'g')) AS x) s;
$$;

-- Reemplaza todo el censo de una temporada. p_filas: [{"cuit", "razonsocial", "vinedo",
-- "kg_maximo"}]. Un mismo viñedo repetido en el archivo suma sus kilos.
CREATE OR REPLACE FUNCTION fila.reemplazar_censo(
    p_temporada integer, p_filas jsonb, p_archivo text, p_actor text
) RETURNS TABLE (filas integer, productores integer, kg bigint)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v_malas integer;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién carga el censo' USING ERRCODE = 'P0001';
    END IF;
    IF p_temporada IS NULL OR p_temporada NOT BETWEEN 2000 AND 2100 THEN
        RAISE EXCEPTION 'la temporada no es válida' USING ERRCODE = 'P0001';
    END IF;
    IF p_filas IS NULL OR jsonb_typeof(p_filas) <> 'array' OR jsonb_array_length(p_filas) NOT BETWEEN 1 AND 50000 THEN
        RAISE EXCEPTION 'el censo tiene que tener entre 1 y 50.000 filas' USING ERRCODE = 'P0001';
    END IF;
    SELECT count(*) INTO v_malas
      FROM jsonb_to_recordset(p_filas) AS x(cuit text, razonsocial text, vinedo text, kg_maximo numeric)
     WHERE COALESCE(regexp_replace(x.cuit, '\D', '', 'g'), '') !~ '^[0-9]{11}$'
        OR fila._vinedo_normal(x.vinedo) IS NULL OR char_length(fila._vinedo_normal(x.vinedo)) > 30
        OR x.kg_maximo IS NULL OR x.kg_maximo NOT BETWEEN 0 AND 100000000;
    IF v_malas > 0 THEN
        RAISE EXCEPTION 'hay % filas del censo sin CUIT, sin viñedo o con kilos inválidos', v_malas
            USING ERRCODE = 'P0001';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('censo_vinedo:' || p_temporada));
    DELETE FROM fila.censo_vinedo WHERE temporada = p_temporada;
    INSERT INTO fila.censo_vinedo (temporada, clientecuit, razonsocial, vinedo, kg_maximo, archivo, cargado_por)
    SELECT p_temporada, c.cuit, left(max(NULLIF(btrim(c.razonsocial), '')), 200), c.vinedo,
           LEAST(sum(c.kg)::bigint, 100000000), left(p_archivo, 200), left(p_actor, 100)
      FROM (SELECT regexp_replace(x.cuit, '\D', '', 'g') AS cuit, x.razonsocial,
                   fila._vinedo_normal(x.vinedo) AS vinedo, round(x.kg_maximo) AS kg
              FROM jsonb_to_recordset(p_filas) AS x(cuit text, razonsocial text, vinedo text, kg_maximo numeric)) c
     GROUP BY c.cuit, c.vinedo;
    INSERT INTO fila.evento (tipo, actor, detalle)
    SELECT 'censo_reemplazado', left(p_actor, 100),
           jsonb_build_object('temporada', p_temporada, 'archivo', left(p_archivo, 200), 'filas', count(*),
                              'kg', sum(c.kg_maximo))
      FROM fila.censo_vinedo c WHERE c.temporada = p_temporada;
    RETURN QUERY SELECT count(*)::integer, count(DISTINCT c.clientecuit)::integer, COALESCE(sum(c.kg_maximo), 0)::bigint
                   FROM fila.censo_vinedo c WHERE c.temporada = p_temporada;
END $$;

-- Ofertas: el viñedo del censo y el destino (vino o mosto) que fija la bodega. La planta la
-- elige la bodega: una oferta nueva del bot llega sin planta.
ALTER TABLE fila.oferta ADD COLUMN IF NOT EXISTS vinedo text
    CHECK (vinedo IS NULL OR char_length(vinedo) BETWEEN 1 AND 30);
ALTER TABLE fila.oferta ADD COLUMN IF NOT EXISTS destino text
    CHECK (destino IS NULL OR destino IN ('vino', 'mosto'));
ALTER TABLE fila.oferta ALTER COLUMN sede DROP NOT NULL;
ALTER TABLE fila.turno ADD COLUMN IF NOT EXISTS destino text
    CHECK (destino IS NULL OR destino IN ('vino', 'mosto'));

-- Los viñedos del censo de un productor, para que el bot los ofrezca.
CREATE OR REPLACE FUNCTION fila.bot_vinedos(p_telefono text, p_cuit text)
RETURNS TABLE (vinedo text, kg_maximo bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    SELECT c.vinedo, c.kg_maximo FROM fila.censo_vinedo c
     WHERE c.clientecuit = p_cuit AND c.temporada = fila._temporada_oferta()
       AND EXISTS (SELECT 1 FROM consulta.telefono_productor t
                    WHERE t.telefono = p_telefono AND t.clientecuit = p_cuit AND t.activo
                      AND 'pedir_turnos' = ANY(t.tareas))
     ORDER BY c.kg_maximo DESC, c.vinedo LIMIT 30;
$$;

-- Igual que en 038, pero la planta puede faltar (la fija la bodega después).
CREATE OR REPLACE FUNCTION fila._validar_oferta(
    p_sede text, p_cuit text, p_variedad text, p_kg bigint, p_organica boolean
) RETURNS void
LANGUAGE plpgsql SET search_path = fila, pg_temp AS $$
BEGIN
    IF p_sede IS NOT NULL AND p_sede !~ '^[a-z0-9_-]{2,30}$' THEN
        RAISE EXCEPTION 'bodega inválida' USING ERRCODE = 'P0001';
    END IF;
    IF p_variedad IS NULL OR char_length(btrim(p_variedad)) NOT BETWEEN 1 AND 60 THEN
        RAISE EXCEPTION 'falta la variedad' USING ERRCODE = 'P0001';
    END IF;
    IF p_kg IS NULL OR p_kg NOT BETWEEN 1000 AND 50000000 THEN
        RAISE EXCEPTION 'los kilos ofrecidos tienen que estar entre 1.000 y 50.000.000' USING ERRCODE = 'P0001';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM fila.productor WHERE clientecuit = p_cuit) THEN
        RAISE EXCEPTION 'el productor no está en la lista' USING ERRCODE = 'P0001';
    END IF;
    IF COALESCE(p_organica, false) AND NOT EXISTS (
        SELECT 1 FROM fila.productor_organico
         WHERE clientecuit = p_cuit AND (vence IS NULL OR vence >= (now() AT TIME ZONE 'America/Argentina/San_Juan')::date)
    ) THEN
        RAISE EXCEPTION 'el productor no tiene certificado orgánico vigente' USING ERRCODE = 'P0001';
    END IF;
END $$;

-- Igual que en 038 y además el viñedo. Cambia la firma: el llamado de antes (8 datos) sigue
-- sirviendo porque el viñedo es opcional.
DROP FUNCTION IF EXISTS fila.ofrecer_uva_whatsapp(uuid, text, text, text, text, bigint, boolean, text);
CREATE OR REPLACE FUNCTION fila.ofrecer_uva_whatsapp(
    p_pedido uuid, p_sede text, p_cuit text, p_codigo text, p_variedad text, p_kg bigint,
    p_organica boolean, p_telefono text, p_vinedo text DEFAULT NULL
) RETURNS fila.oferta
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v fila.oferta;
BEGIN
    IF p_telefono IS NULL OR p_telefono !~ '^[0-9]{8,20}$' THEN
        RAISE EXCEPTION 'teléfono inválido' USING ERRCODE = 'P0001';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM consulta.telefono_productor
                    WHERE telefono = p_telefono AND clientecuit = p_cuit AND activo
                      AND 'pedir_turnos' = ANY(tareas)) THEN
        RAISE EXCEPTION 'este número no puede ofrecer uva para esa cuenta' USING ERRCODE = 'P0001';
    END IF;
    SELECT * INTO v FROM fila.oferta
     WHERE pedido = p_pedido AND lower(btrim(variedad)) = lower(btrim(p_variedad));
    IF v.id IS NOT NULL THEN
        RETURN v;
    END IF;
    IF p_vinedo IS NOT NULL AND (fila._vinedo_normal(p_vinedo) IS NULL OR char_length(fila._vinedo_normal(p_vinedo)) > 30) THEN
        RAISE EXCEPTION 'el número de viñedo no es válido' USING ERRCODE = 'P0001';
    END IF;
    PERFORM fila._validar_oferta(p_sede, p_cuit, p_variedad, p_kg, p_organica);
    INSERT INTO fila.oferta (pedido, temporada, sede, clientecuit, clientecodigo, variedad, kg, kg_a_programar,
                             organica, canal, pedido_por, telefono, vinedo)
    VALUES (p_pedido, fila._temporada_oferta(), p_sede, p_cuit, NULLIF(btrim(p_codigo), ''), btrim(p_variedad), p_kg, p_kg,
            COALESCE(p_organica, false), 'whatsapp', 'whatsapp:' || p_telefono, p_telefono, fila._vinedo_normal(p_vinedo))
    RETURNING * INTO v;
    INSERT INTO fila.evento (oferta_id, tipo, actor) VALUES (v.id, 'oferta_whatsapp', 'whatsapp:' || p_telefono);
    RETURN v;
END $$;

-- Igual que en 038 y además el viñedo y el destino. El llamado de antes (8 datos) sigue sirviendo.
DROP FUNCTION IF EXISTS fila.cargar_oferta_bodega(text, text, text, text, text, bigint, boolean, text);
CREATE OR REPLACE FUNCTION fila.cargar_oferta_bodega(
    p_sede text, p_cuit text, p_nombre_nuevo text, p_codigo text, p_variedad text,
    p_kg bigint, p_organica boolean, p_actor text, p_vinedo text DEFAULT NULL, p_destino text DEFAULT NULL
) RETURNS fila.oferta
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v fila.oferta;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién carga la oferta' USING ERRCODE = 'P0001';
    END IF;
    IF p_cuit IS NULL OR p_cuit !~ '^[0-9]{11}$' THEN
        RAISE EXCEPTION 'el CUIT tiene que tener 11 números' USING ERRCODE = 'P0001';
    END IF;
    IF p_destino IS NOT NULL AND p_destino NOT IN ('vino', 'mosto') THEN
        RAISE EXCEPTION 'el destino es vino o mosto' USING ERRCODE = 'P0001';
    END IF;
    IF p_vinedo IS NOT NULL AND (fila._vinedo_normal(p_vinedo) IS NULL OR char_length(fila._vinedo_normal(p_vinedo)) > 30) THEN
        RAISE EXCEPTION 'el número de viñedo no es válido' USING ERRCODE = 'P0001';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM fila.productor WHERE clientecuit = p_cuit) THEN
        IF p_nombre_nuevo IS NULL OR char_length(btrim(p_nombre_nuevo)) NOT BETWEEN 2 AND 120 THEN
            RAISE EXCEPTION 'el productor no está en la lista: cargá su nombre para darlo de alta' USING ERRCODE = 'P0001';
        END IF;
        INSERT INTO fila.productor (clientecuit, razonsocial, busqueda, alta_preliminar_por)
        VALUES (p_cuit, upper(btrim(p_nombre_nuevo)), lower(btrim(p_nombre_nuevo)) || ' ' || p_cuit,
                left(p_actor, 100));
    END IF;
    PERFORM fila._validar_oferta(p_sede, p_cuit, p_variedad, p_kg, p_organica);
    INSERT INTO fila.oferta (pedido, temporada, sede, clientecuit, clientecodigo, variedad, kg, kg_a_programar,
                             organica, canal, pedido_por, vinedo, destino)
    VALUES (gen_random_uuid(), fila._temporada_oferta(), p_sede, p_cuit, NULLIF(btrim(p_codigo), ''), btrim(p_variedad), p_kg, p_kg,
            COALESCE(p_organica, false), 'bodega', left(p_actor, 100), fila._vinedo_normal(p_vinedo), p_destino)
    RETURNING * INTO v;
    INSERT INTO fila.evento (oferta_id, tipo, actor) VALUES (v.id, 'oferta_bodega', left(p_actor, 100));
    RETURN v;
END $$;

-- La bodega fija la planta, el destino y el viñedo de una oferta (cada uno, si viene). La planta
-- sólo cambia mientras la oferta no tenga días; el destino pasa también a los turnos que no
-- recibieron camiones. La orgánica va sólo a una planta que la recibe; con la cosecha orgánica
-- de esa planta cerrada pasa a convencional (como en 051).
CREATE OR REPLACE FUNCTION fila.asignar_planta_oferta(
    p_id bigint, p_sede text, p_destino text, p_vinedo text, p_actor text
) RETURNS fila.oferta
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v fila.oferta;
    v_antes fila.oferta;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién hace el cambio' USING ERRCODE = 'P0001';
    END IF;
    IF p_sede IS NOT NULL AND p_sede !~ '^[a-z0-9_-]{2,30}$' THEN
        RAISE EXCEPTION 'planta inválida' USING ERRCODE = 'P0001';
    END IF;
    IF p_destino IS NOT NULL AND p_destino NOT IN ('vino', 'mosto') THEN
        RAISE EXCEPTION 'el destino es vino o mosto' USING ERRCODE = 'P0001';
    END IF;
    IF p_vinedo IS NOT NULL AND (fila._vinedo_normal(p_vinedo) IS NULL OR char_length(fila._vinedo_normal(p_vinedo)) > 30) THEN
        RAISE EXCEPTION 'el número de viñedo no es válido' USING ERRCODE = 'P0001';
    END IF;
    SELECT * INTO v_antes FROM fila.oferta WHERE id = p_id FOR UPDATE;
    IF v_antes.id IS NULL THEN
        RAISE EXCEPTION 'la oferta no existe' USING ERRCODE = 'P0001';
    END IF;
    IF v_antes.estado = 'desestimada' THEN
        RAISE EXCEPTION 'la oferta fue desestimada' USING ERRCODE = 'P0001';
    END IF;
    v := v_antes;
    IF p_sede IS NOT NULL AND p_sede IS DISTINCT FROM v_antes.sede THEN
        IF v_antes.estado = 'asignada' THEN
            RAISE EXCEPTION 'la oferta ya tiene días en una planta: detenela o cancelá sus turnos antes de cambiarla'
                USING ERRCODE = 'P0001';
        END IF;
        IF v_antes.organica THEN
            IF NOT EXISTS (SELECT 1 FROM fila.parametro_organica WHERE sede = p_sede AND recibe_organica) THEN
                RAISE EXCEPTION 'la planta % no recibe uva orgánica', fila._nombre_bodega(p_sede) USING ERRCODE = 'P0001';
            END IF;
            v.organica := NOT fila.cosecha_organica_cerrada(p_sede);
        END IF;
        v.sede := p_sede;
    END IF;
    v.destino := COALESCE(p_destino, v_antes.destino);
    v.vinedo := COALESCE(fila._vinedo_normal(p_vinedo), v_antes.vinedo);
    UPDATE fila.oferta SET sede = v.sede, destino = v.destino, vinedo = v.vinedo, organica = v.organica,
           actualizado_por = left(p_actor, 100), actualizado_en = now()
     WHERE id = p_id RETURNING * INTO v;
    IF v.destino IS DISTINCT FROM v_antes.destino THEN
        UPDATE fila.turno SET destino = v.destino
         WHERE oferta_id = v.id AND estado = 'activo' AND camiones_usados < camiones AND fecha >= fila._hoy();
    END IF;
    INSERT INTO fila.evento (oferta_id, tipo, actor, detalle)
    VALUES (v.id, 'oferta_planta', left(p_actor, 100),
            jsonb_build_object('sede', jsonb_build_object('antes', v_antes.sede, 'despues', v.sede),
                               'destino', jsonb_build_object('antes', v_antes.destino, 'despues', v.destino),
                               'vinedo', jsonb_build_object('antes', v_antes.vinedo, 'despues', v.vinedo),
                               'organica', jsonb_build_object('antes', v_antes.organica, 'despues', v.organica)));
    RETURN v;
END $$;

-- Igual que en 038, y además: hace falta la planta, y cada turno lleva el destino de la oferta.
CREATE OR REPLACE FUNCTION fila.asignar_oferta(
    p_id bigint, p_fechas date[], p_camiones integer[], p_kg_por_camion integer[],
    p_kg_dia integer, p_actor text, p_aviso text
) RETURNS SETOF fila.turno
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_hoy date := (now() AT TIME ZONE 'America/Argentina/San_Juan')::date;
    v fila.oferta;
    v_total bigint := 0;
    v_turno fila.turno;
    i integer;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién asigna' USING ERRCODE = 'P0001';
    END IF;
    SELECT * INTO v FROM fila.oferta WHERE id = p_id FOR UPDATE;
    IF v.id IS NULL THEN
        RAISE EXCEPTION 'la oferta no existe' USING ERRCODE = 'P0001';
    END IF;
    IF v.sede IS NULL THEN
        RAISE EXCEPTION 'elegí primero la planta de la oferta' USING ERRCODE = 'P0001';
    END IF;
    IF v.estado NOT IN ('pendiente', 'detenida') THEN
        RAISE EXCEPTION 'la oferta ya tiene días asignados o fue desestimada' USING ERRCODE = 'P0001';
    END IF;
    IF p_kg_dia IS NULL OR p_kg_dia NOT BETWEEN 1000 AND 2000000 THEN
        RAISE EXCEPTION 'kilos por día fuera de rango' USING ERRCODE = 'P0001';
    END IF;
    IF p_fechas IS NULL OR cardinality(p_fechas) = 0
       OR cardinality(p_fechas) <> cardinality(p_camiones)
       OR cardinality(p_fechas) <> cardinality(p_kg_por_camion) THEN
        RAISE EXCEPTION 'el reparto de días está incompleto' USING ERRCODE = 'P0001';
    END IF;
    IF cardinality(p_fechas) > 120 THEN
        RAISE EXCEPTION 'son demasiados días para una oferta' USING ERRCODE = 'P0001';
    END IF;
    IF (SELECT count(DISTINCT f) FROM unnest(p_fechas) f) <> cardinality(p_fechas) THEN
        RAISE EXCEPTION 'hay días repetidos' USING ERRCODE = 'P0001';
    END IF;
    FOR i IN 1 .. cardinality(p_fechas) LOOP
        IF p_fechas[i] < v_hoy OR p_fechas[i] > v_hoy + 365 THEN
            RAISE EXCEPTION 'los días tienen que ser de hoy en adelante y dentro del año' USING ERRCODE = 'P0001';
        END IF;
        IF extract(isodow FROM p_fechas[i]) = 7 THEN
            RAISE EXCEPTION 'no se asignan domingos' USING ERRCODE = 'P0001';
        END IF;
        IF p_camiones[i] NOT BETWEEN 1 AND 50 OR p_kg_por_camion[i] NOT BETWEEN 1000 AND 40000 THEN
            RAISE EXCEPTION 'un día quedó fuera de los rangos de camiones o kilos' USING ERRCODE = 'P0001';
        END IF;
        v_total := v_total + p_camiones[i]::bigint * p_kg_por_camion[i];
    END LOOP;
    -- El reparto redondea camiones enteros: se admite hasta un camión de diferencia por día.
    IF abs(v_total - v.kg_a_programar) > cardinality(p_fechas)::bigint * 1000 THEN
        RAISE EXCEPTION 'el reparto no suma los kilos ofrecidos' USING ERRCODE = 'P0001';
    END IF;
    IF v.organica AND NOT EXISTS (
        SELECT 1 FROM fila.productor_organico
         WHERE clientecuit = v.clientecuit AND (vence IS NULL OR vence >= p_fechas[cardinality(p_fechas)])
    ) THEN
        RAISE EXCEPTION 'el productor no tiene certificado orgánico vigente para esos días' USING ERRCODE = 'P0001';
    END IF;

    FOR i IN 1 .. cardinality(p_fechas) LOOP
        INSERT INTO fila.turno (sede, fecha, clientecuit, clientecodigo, camiones, kg_por_camion,
                                declara_organica, pedido_por, canal, oferta_id, destino)
        VALUES (v.sede, p_fechas[i], v.clientecuit, v.clientecodigo, p_camiones[i], p_kg_por_camion[i],
                v.organica, left(p_actor, 100), 'bodega', v.id, v.destino)
        RETURNING * INTO v_turno;
        RETURN NEXT v_turno;
    END LOOP;

    UPDATE fila.oferta SET estado = 'asignada', kg_dia = p_kg_dia, detenida_hasta = NULL,
           actualizado_por = left(p_actor, 100), actualizado_en = now()
     WHERE id = v.id RETURNING * INTO v;
    INSERT INTO fila.ritmo_productor (clientecuit, sede, kg_dia, actualizado_por)
    VALUES (v.clientecuit, v.sede, p_kg_dia, left(p_actor, 100))
    ON CONFLICT (clientecuit, sede) DO UPDATE
        SET kg_dia = EXCLUDED.kg_dia, actualizado_por = EXCLUDED.actualizado_por, actualizado_en = now();
    INSERT INTO fila.evento (oferta_id, tipo, actor, detalle)
    VALUES (v.id, 'oferta_asignada', left(p_actor, 100),
            jsonb_build_object('desde', p_fechas[1], 'hasta', p_fechas[cardinality(p_fechas)],
                               'dias', cardinality(p_fechas), 'kg_dia', p_kg_dia));
    PERFORM fila._encolar_aviso(v, p_aviso);
END $$;

-- El destino de un turno (los cargados a mano en el calendario o para corregir uno).
CREATE OR REPLACE FUNCTION fila.fijar_destino_turno(p_id bigint, p_sede text, p_destino text, p_actor text)
RETURNS fila.turno
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v fila.turno;
    v_antes text;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién hace el cambio' USING ERRCODE = 'P0001';
    END IF;
    IF p_destino IS NOT NULL AND p_destino NOT IN ('vino', 'mosto') THEN
        RAISE EXCEPTION 'el destino es vino o mosto' USING ERRCODE = 'P0001';
    END IF;
    SELECT destino INTO v_antes FROM fila.turno WHERE id = p_id AND sede = p_sede FOR UPDATE;
    UPDATE fila.turno SET destino = p_destino
     WHERE id = p_id AND sede = p_sede AND estado = 'activo'
    RETURNING * INTO v;
    IF v.id IS NULL THEN
        RAISE EXCEPTION 'el turno no existe o está cancelado' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO fila.evento (turno_id, tipo, actor, detalle)
    VALUES (v.id, 'turno_destino', left(p_actor, 100), jsonb_build_object('antes', v_antes, 'despues', p_destino));
    RETURN v;
END $$;


-- ==========================================================================================
-- 3. Número de orden
-- ==========================================================================================

CREATE TABLE IF NOT EXISTS fila.numero_orden (
    id bigserial PRIMARY KEY,
    pedido uuid NOT NULL,                    -- el mismo pedido del bot no da dos veces
    sede text NOT NULL,
    temporada integer NOT NULL,
    numero integer NOT NULL CHECK (numero > 0),
    clientecuit text NOT NULL,
    turno_id bigint NOT NULL REFERENCES fila.turno(id),
    telefono text,
    pedido_en timestamptz NOT NULL DEFAULT now(),
    vence_en timestamptz NOT NULL,
    -- vigente → usado (la guardia confirmó el camión) | vencido | anulado (se canceló el turno).
    estado text NOT NULL DEFAULT 'vigente' CHECK (estado IN ('vigente', 'usado', 'vencido', 'anulado')),
    viaje_id bigint REFERENCES fila.viaje(id),
    usado_en timestamptz,
    CHECK ((estado = 'usado') = (viaje_id IS NOT NULL)),
    UNIQUE (sede, temporada, numero)
);
CREATE INDEX IF NOT EXISTS ix_numero_orden_vigente ON fila.numero_orden (sede, clientecuit) WHERE estado = 'vigente';
CREATE INDEX IF NOT EXISTS ix_numero_orden_pedido ON fila.numero_orden (pedido);
CREATE INDEX IF NOT EXISTS ix_numero_orden_turno ON fila.numero_orden (turno_id);

ALTER TABLE fila.viaje ADD COLUMN IF NOT EXISTS numero_orden integer;
-- 6. Lagares: de dónde viene la uva (finca propia o terceros), a qué va y a qué lagar la llamaron.
ALTER TABLE fila.viaje ADD COLUMN IF NOT EXISTS destino text CHECK (destino IS NULL OR destino IN ('vino', 'mosto'));
ALTER TABLE fila.viaje ADD COLUMN IF NOT EXISTS origen_uva text
    CHECK (origen_uva IS NULL OR origen_uva IN ('propia', 'terceros'));
ALTER TABLE fila.viaje ADD COLUMN IF NOT EXISTS lagar smallint CHECK (lagar IS NULL OR lagar BETWEEN 1 AND 99);
-- 4. °Brix medido en báscula.
ALTER TABLE fila.viaje ADD COLUMN IF NOT EXISTS brix numeric(4, 1) CHECK (brix IS NULL OR brix BETWEEN 0 AND 40);
ALTER TABLE fila.viaje ADD COLUMN IF NOT EXISTS brix_por text;
ALTER TABLE fila.viaje ADD COLUMN IF NOT EXISTS brix_en timestamptz;

CREATE OR REPLACE FUNCTION fila._vencer_numeros() RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v_n integer;
BEGIN
    UPDATE fila.numero_orden SET estado = 'vencido' WHERE estado = 'vigente' AND vence_en < now();
    GET DIAGNOSTICS v_n = ROW_COUNT;
    UPDATE fila.numero_orden n SET estado = 'anulado'
      FROM fila.turno t
     WHERE n.estado = 'vigente' AND t.id = n.turno_id AND t.estado <> 'activo';
    RETURN v_n;
END $$;

-- Hasta cuándo vale un número pedido ahora para un turno de ese día.
CREATE OR REPLACE FUNCTION fila._vence_numero(p_fecha date) RETURNS timestamptz
LANGUAGE sql STABLE SET search_path = fila, pg_temp AS $$
    SELECT CASE WHEN p.ventana_orden_modo = 'dia'
                THEN ((p_fecha + 1)::timestamp AT TIME ZONE 'America/Argentina/San_Juan')
                ELSE now() + make_interval(hours => p.ventana_orden_horas) END
      FROM fila.parametro_fila p WHERE p.id = 1;
$$;

-- Los turnos de un productor para los que se puede pedir número ahora: activos, con camiones
-- sin número y de un día que cae dentro de la ventana (por horas: hasta donde llega la ventana;
-- por día: hoy o mañana).
CREATE OR REPLACE FUNCTION fila.turnos_para_numero(p_telefono text, p_cuit text)
RETURNS TABLE (turno_id bigint, sede text, fecha date, camiones integer, libres integer, vence_en timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_par fila.parametro_fila;
    v_hasta date;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM consulta.telefono_productor tp
                    WHERE tp.telefono = p_telefono AND tp.clientecuit = p_cuit AND tp.activo
                      AND 'pedir_turnos' = ANY(tp.tareas)) THEN
        RETURN;
    END IF;
    PERFORM fila._vencer_numeros();
    SELECT * INTO v_par FROM fila.parametro_fila WHERE id = 1;
    v_hasta := CASE WHEN v_par.ventana_orden_modo = 'dia' THEN fila._hoy() + 1
                    ELSE ((now() + make_interval(hours => v_par.ventana_orden_horas))
                          AT TIME ZONE 'America/Argentina/San_Juan')::date END;
    RETURN QUERY
        SELECT t.id, t.sede, t.fecha, t.camiones,
               (t.camiones - t.camiones_usados
                - (SELECT count(*) FROM fila.numero_orden n WHERE n.turno_id = t.id AND n.estado = 'vigente'))::integer,
               fila._vence_numero(t.fecha)
          FROM fila.turno t
         WHERE t.clientecuit = p_cuit AND t.estado = 'activo' AND t.sede IS NOT NULL
           AND t.fecha BETWEEN fila._hoy() AND v_hasta
           AND t.camiones - t.camiones_usados
               - (SELECT count(*) FROM fila.numero_orden n WHERE n.turno_id = t.id AND n.estado = 'vigente') > 0
         ORDER BY t.fecha, t.sede, t.id;
END $$;

-- El bot pide p_camiones números seguidos para un turno. El número es el lugar en la fila de esa
-- planta en la temporada. Reintentar el mismo pedido devuelve los mismos números.
CREATE OR REPLACE FUNCTION fila.pedir_numero_orden(
    p_pedido uuid, p_telefono text, p_cuit text, p_turno bigint, p_camiones integer
) RETURNS SETOF fila.numero_orden
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_turno fila.turno;
    v_libres integer;
    v_temporada integer := fila._temporada_oferta();
    v_siguiente integer;
    v_vence timestamptz;
    v_ok boolean;
BEGIN
    IF EXISTS (SELECT 1 FROM fila.numero_orden WHERE pedido = p_pedido) THEN
        RETURN QUERY SELECT * FROM fila.numero_orden WHERE pedido = p_pedido ORDER BY numero;
        RETURN;
    END IF;
    IF p_camiones IS NULL OR p_camiones NOT BETWEEN 1 AND 20 THEN
        RAISE EXCEPTION 'se piden entre 1 y 20 números por vez' USING ERRCODE = 'P0001';
    END IF;
    SELECT EXISTS (SELECT 1 FROM fila.turnos_para_numero(p_telefono, p_cuit) x WHERE x.turno_id = p_turno)
      INTO v_ok;
    SELECT * INTO v_turno FROM fila.turno WHERE id = p_turno AND clientecuit = p_cuit FOR UPDATE;
    IF NOT v_ok OR v_turno.id IS NULL THEN
        RAISE EXCEPTION 'ese turno no está dentro de la ventana para pedir número' USING ERRCODE = 'P0001';
    END IF;
    v_libres := v_turno.camiones - v_turno.camiones_usados
        - (SELECT count(*) FROM fila.numero_orden n WHERE n.turno_id = v_turno.id AND n.estado = 'vigente');
    IF p_camiones > v_libres THEN
        RAISE EXCEPTION 'a ese turno le quedan % camiones sin número', v_libres USING ERRCODE = 'P0001';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('numero_orden:' || v_turno.sede || ':' || v_temporada));
    SELECT COALESCE(max(numero), 0) + 1 INTO v_siguiente
      FROM fila.numero_orden WHERE sede = v_turno.sede AND temporada = v_temporada;
    v_vence := fila._vence_numero(v_turno.fecha);
    INSERT INTO fila.numero_orden (pedido, sede, temporada, numero, clientecuit, turno_id, telefono, vence_en)
    SELECT p_pedido, v_turno.sede, v_temporada, v_siguiente + g - 1, p_cuit, v_turno.id, p_telefono, v_vence
      FROM generate_series(1, p_camiones) g;
    INSERT INTO fila.evento (turno_id, tipo, actor, detalle)
    VALUES (v_turno.id, 'numero_orden', 'whatsapp:' || p_telefono,
            jsonb_build_object('desde', v_siguiente, 'hasta', v_siguiente + p_camiones - 1, 'vence_en', v_vence));
    RETURN QUERY SELECT * FROM fila.numero_orden WHERE pedido = p_pedido ORDER BY numero;
END $$;

-- «Mis turnos»: los números vigentes de las cuentas de ese teléfono.
CREATE OR REPLACE FUNCTION fila.bot_numeros(p_telefono text, p_cuits text[])
RETURNS TABLE (sede text, numero integer, clientecuit text, fecha date, vence_en timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
BEGIN
    PERFORM fila._vencer_numeros();
    RETURN QUERY
        SELECT n.sede, n.numero, n.clientecuit, t.fecha, n.vence_en
          FROM fila.numero_orden n JOIN fila.turno t ON t.id = n.turno_id
         WHERE n.estado = 'vigente' AND n.clientecuit = ANY(p_cuits)
           AND EXISTS (SELECT 1 FROM consulta.telefono_productor tp
                        WHERE tp.telefono = p_telefono AND tp.clientecuit = n.clientecuit AND tp.activo
                          AND 'pedir_turnos' = ANY(tp.tareas))
         ORDER BY n.sede, n.numero LIMIT 40;
END $$;


-- ==========================================================================================
-- 4. °Brix
-- ==========================================================================================

-- Báscula carga (o corrige) el °Brix de un camión que ya pasó el portón.
CREATE OR REPLACE FUNCTION fila.cargar_brix(p_viaje bigint, p_brix numeric, p_actor text)
RETURNS TABLE (id bigint, brix numeric, brix_por text, brix_en timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v fila.viaje;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién carga el °Brix' USING ERRCODE = 'P0001';
    END IF;
    IF p_brix IS NULL OR p_brix NOT BETWEEN 0 AND 40 THEN
        RAISE EXCEPTION 'el °Brix tiene que estar entre 0 y 40' USING ERRCODE = 'P0001';
    END IF;
    SELECT * INTO v FROM fila.viaje x WHERE x.id = p_viaje FOR UPDATE;
    IF v.id IS NULL OR v.estado NOT IN ('en_espera', 'llamado', 'en_bascula', 'descargado') THEN
        RAISE EXCEPTION 'ese camión no está en la fila ni descargado' USING ERRCODE = 'P0001';
    END IF;
    UPDATE fila.viaje x SET brix = round(p_brix, 1), brix_por = left(p_actor, 100), brix_en = now()
     WHERE x.id = p_viaje;
    INSERT INTO fila.evento (viaje_id, tipo, actor, detalle)
    VALUES (p_viaje, 'brix', left(p_actor, 100), jsonb_build_object('antes', v.brix, 'despues', round(p_brix, 1)));
    RETURN QUERY SELECT x.id, x.brix, x.brix_por, x.brix_en FROM fila.viaje x WHERE x.id = p_viaje;
END $$;

-- El °Brix de cada descarga (por el camión de la fila que quedó unido a ella). Lo leen el
-- comprobante de descarga, el detalle de entregas del bot y Gestión.
CREATE OR REPLACE VIEW consulta.brix_descarga AS
    SELECT d.sede, d.ciu, v.brix
      FROM fila.viaje v JOIN consulta.descarga_publica d ON d.id_suite = v.descarga_id
     WHERE v.brix IS NOT NULL;


-- ==========================================================================================
-- 5. Orgánica por orden de compra y cupo por planta
-- ==========================================================================================

CREATE TABLE IF NOT EXISTS fila.orden_compra (
    id bigserial PRIMARY KEY,
    temporada integer NOT NULL CHECK (temporada BETWEEN 2000 AND 2100),
    clientecuit text NOT NULL CHECK (clientecuit ~ '^[0-9]{11}$'),
    numero text NOT NULL CHECK (char_length(numero) BETWEEN 1 AND 40),
    descripcion text NOT NULL CHECK (char_length(descripcion) BETWEEN 1 AND 500),
    organica boolean NOT NULL,
    origen text NOT NULL CHECK (origen IN ('oracle', 'excel', 'manual')),
    cargada_por text NOT NULL,
    cargada_en timestamptz NOT NULL DEFAULT now(),
    UNIQUE (temporada, clientecuit, numero)
);
CREATE INDEX IF NOT EXISTS ix_orden_compra_organica ON fila.orden_compra (temporada, clientecuit) WHERE organica;

CREATE OR REPLACE FUNCTION fila._sin_acentos(p_texto text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = fila, pg_temp AS $$
    SELECT translate(lower(COALESCE(p_texto, '')), 'áéíóúüàèìòù', 'aeiouuaeiou');
$$;

CREATE OR REPLACE FUNCTION fila._es_organica(p_descripcion text, p_palabras text[]) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path = fila, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM unnest(p_palabras) w
                    WHERE btrim(w) <> '' AND position(fila._sin_acentos(btrim(w)) IN fila._sin_acentos(p_descripcion)) > 0);
$$;

-- Carga (o actualiza) órdenes de compra de una temporada. p_filas: [{"cuit", "numero",
-- "descripcion"}]. Las que tienen una palabra de orgánica dejan al productor como orgánico hasta
-- el 30/06 de la temporada, salvo que ya tenga un certificado que vence después o no vence.
CREATE OR REPLACE FUNCTION fila.cargar_ordenes_compra(
    p_temporada integer, p_filas jsonb, p_origen text, p_actor text
) RETURNS TABLE (ordenes integer, organicas integer, productores_organicos integer)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_palabras text[];
    v_malas integer;
    v_ordenes integer;
    v_organicas integer;
    v_productores integer;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién carga las órdenes de compra' USING ERRCODE = 'P0001';
    END IF;
    IF p_origen IS NULL OR p_origen NOT IN ('oracle', 'excel', 'manual') THEN
        RAISE EXCEPTION 'origen inválido' USING ERRCODE = 'P0001';
    END IF;
    IF p_temporada IS NULL OR p_temporada NOT BETWEEN 2000 AND 2100 THEN
        RAISE EXCEPTION 'la temporada no es válida' USING ERRCODE = 'P0001';
    END IF;
    IF p_filas IS NULL OR jsonb_typeof(p_filas) <> 'array' OR jsonb_array_length(p_filas) NOT BETWEEN 1 AND 50000 THEN
        RAISE EXCEPTION 'tienen que ser entre 1 y 50.000 órdenes de compra' USING ERRCODE = 'P0001';
    END IF;
    SELECT count(*) INTO v_malas
      FROM jsonb_to_recordset(p_filas) AS x(cuit text, numero text, descripcion text)
     WHERE COALESCE(regexp_replace(x.cuit, '\D', '', 'g'), '') !~ '^[0-9]{11}$'
        OR char_length(btrim(COALESCE(x.numero, ''))) NOT BETWEEN 1 AND 40
        OR char_length(btrim(COALESCE(x.descripcion, ''))) = 0;
    IF v_malas > 0 THEN
        RAISE EXCEPTION 'hay % órdenes de compra sin CUIT, sin número o sin descripción', v_malas USING ERRCODE = 'P0001';
    END IF;
    SELECT palabras_organica INTO v_palabras FROM fila.parametro_fila WHERE id = 1;
    WITH entrada AS (
        SELECT DISTINCT ON (cuit, numero) cuit, numero, descripcion
          FROM (SELECT regexp_replace(x.cuit, '\D', '', 'g') AS cuit, btrim(x.numero) AS numero,
                       left(btrim(x.descripcion), 500) AS descripcion
                  FROM jsonb_to_recordset(p_filas) AS x(cuit text, numero text, descripcion text)) e
         ORDER BY cuit, numero, descripcion
    ), guardadas AS (
        INSERT INTO fila.orden_compra AS o (temporada, clientecuit, numero, descripcion, organica, origen, cargada_por)
        SELECT p_temporada, e.cuit, e.numero, e.descripcion, fila._es_organica(e.descripcion, v_palabras),
               p_origen, left(p_actor, 100)
          FROM entrada e
        ON CONFLICT (temporada, clientecuit, numero) DO UPDATE
            SET descripcion = EXCLUDED.descripcion, organica = EXCLUDED.organica, origen = EXCLUDED.origen,
                cargada_por = EXCLUDED.cargada_por, cargada_en = now()
        RETURNING o.clientecuit, o.numero, o.organica
    ), certificados AS (
        INSERT INTO fila.productor_organico AS c (clientecuit, certificadora, vence, cargado_por)
        SELECT DISTINCT ON (g.clientecuit) g.clientecuit, left('Orden de compra N.º ' || g.numero, 120),
               make_date(p_temporada, 6, 30), left(p_actor, 100)
          FROM guardadas g WHERE g.organica
         ORDER BY g.clientecuit, g.numero
        ON CONFLICT (clientecuit) DO UPDATE
            SET certificadora = EXCLUDED.certificadora, vence = EXCLUDED.vence,
                cargado_por = EXCLUDED.cargado_por, cargado_en = now()
         WHERE c.vence IS NOT NULL AND c.vence < EXCLUDED.vence
        RETURNING c.clientecuit
    )
    SELECT (SELECT count(*) FROM guardadas), (SELECT count(*) FROM guardadas WHERE organica),
           (SELECT count(DISTINCT clientecuit) FROM guardadas WHERE organica)
      INTO v_ordenes, v_organicas, v_productores;
    INSERT INTO fila.evento (tipo, actor, detalle)
    VALUES ('ordenes_compra', left(p_actor, 100),
            jsonb_build_object('temporada', p_temporada, 'origen', p_origen, 'ordenes', v_ordenes,
                               'organicas', v_organicas));
    RETURN QUERY SELECT v_ordenes, v_organicas, v_productores;
END $$;

-- Kilos orgánicos que entraron en la temporada (camiones recibidos como orgánicos y unidos a su
-- descarga) contra el cupo de la planta. Al llegar al cupo, Báscula ve el aviso y puede cerrar
-- la cosecha orgánica (infra/051).
CREATE OR REPLACE FUNCTION fila.cupo_organica(p_sede text)
RETURNS TABLE (cupo_kg bigint, ingresado_kg bigint, alcanzado boolean, cosecha_cerrada boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    WITH cupo AS (SELECT (SELECT cupo_organica_kg FROM fila.parametro_planta WHERE sede = p_sede) AS kg),
    ingresado AS (
        SELECT COALESCE(sum(d.neto), 0)::bigint AS kg
          FROM fila.viaje v JOIN consulta.descarga_publica d ON d.id_suite = v.descarga_id
         WHERE v.sede = p_sede AND v.recibida_como = 'organica' AND d.estado = 'descargado'
           AND d.fecha >= make_date(fila._temporada_oferta() - 1, 6, 1)
    )
    SELECT c.kg, i.kg, c.kg IS NOT NULL AND i.kg >= c.kg, fila.cosecha_organica_cerrada(p_sede)
      FROM cupo c, ingresado i;
$$;


-- La oferta del bot llega sin planta: si todas las plantas que reciben orgánica ya cerraron la
-- cosecha orgánica (infra/051), el bot no pregunta y la oferta va como convencional.
CREATE OR REPLACE FUNCTION fila.organica_cerrada_en_todas() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM fila.parametro_organica WHERE recibe_organica)
       AND NOT EXISTS (SELECT 1 FROM fila.parametro_organica p
                        WHERE p.recibe_organica AND NOT fila.cosecha_organica_cerrada(p.sede));
$$;

-- ==========================================================================================
-- Permisos
-- ==========================================================================================

REVOKE ALL ON FUNCTION fila.lagares_por_defecto(), fila._validar_lagares(jsonb), fila.lagares(text),
    fila.fijar_parametro_fila(integer, integer, text, text[], text[], text),
    fila.fijar_parametro_planta(text, boolean, bigint, jsonb, text),
    fila._vinedo_normal(text), fila.reemplazar_censo(integer, jsonb, text, text),
    fila.bot_vinedos(text, text),
    fila.ofrecer_uva_whatsapp(uuid, text, text, text, text, bigint, boolean, text, text),
    fila.cargar_oferta_bodega(text, text, text, text, text, bigint, boolean, text, text, text),
    fila.asignar_planta_oferta(bigint, text, text, text, text),
    fila.fijar_destino_turno(bigint, text, text, text),
    fila._vencer_numeros(), fila._vence_numero(date), fila.turnos_para_numero(text, text),
    fila.pedir_numero_orden(uuid, text, text, bigint, integer), fila.bot_numeros(text, text[]),
    fila.cargar_brix(bigint, numeric, text),
    fila._sin_acentos(text), fila._es_organica(text, text[]),
    fila.cargar_ordenes_compra(integer, jsonb, text, text), fila.cupo_organica(text),
    fila.organica_cerrada_en_todas()
    FROM PUBLIC;

-- Gestión (rol gestion_tablero): ve todo, cambia sólo con las funciones.
GRANT SELECT ON fila.parametro_fila, fila.parametro_planta, fila.censo_vinedo, fila.orden_compra,
    fila.numero_orden TO gestion_tablero;
GRANT SELECT (numero_orden, destino, origen_uva, lagar, brix, brix_por, brix_en, recibida_como, turno_id)
    ON fila.viaje TO gestion_tablero;
-- El límite del INV compara el censo con lo que entró de cada viñedo (número de inscripto).
GRANT SELECT (nroinscripto, clientecuit) ON consulta.descarga_publica TO gestion_tablero;
GRANT SELECT ON consulta.brix_descarga TO gestion_tablero;
GRANT EXECUTE ON FUNCTION fila.lagares_por_defecto(), fila.lagares(text), fila._vinedo_normal(text),
    fila.fijar_parametro_fila(integer, integer, text, text[], text[], text),
    fila.fijar_parametro_planta(text, boolean, bigint, jsonb, text),
    fila.reemplazar_censo(integer, jsonb, text, text),
    fila.cargar_oferta_bodega(text, text, text, text, text, bigint, boolean, text, text, text),
    fila.asignar_planta_oferta(bigint, text, text, text, text),
    fila.fijar_destino_turno(bigint, text, text, text),
    fila.cargar_brix(bigint, numeric, text),
    fila.cargar_ordenes_compra(integer, jsonb, text, text), fila.cupo_organica(text)
    TO gestion_tablero;

-- Bot: viñedos del censo, la oferta con viñedo, números de orden y el °Brix del comprobante.
GRANT SELECT (vinedo, destino) ON fila.oferta TO consulta_bot;
GRANT SELECT ON consulta.brix_descarga TO consulta_bot, consulta_lector;
GRANT EXECUTE ON FUNCTION fila.bot_vinedos(text, text),
    fila.ofrecer_uva_whatsapp(uuid, text, text, text, text, bigint, boolean, text, text),
    fila.turnos_para_numero(text, text), fila.pedir_numero_orden(uuid, text, text, bigint, integer),
    fila.bot_numeros(text, text[]), fila.organica_cerrada_en_todas()
    TO consulta_bot;

-- Consola de la guardia y worker de la fila: toman el número al confirmar, ven los lagares y el
-- cupo orgánico.
GRANT SELECT ON fila.parametro_fila, fila.parametro_planta TO fila_guardia, fila_worker;
GRANT SELECT, UPDATE ON fila.numero_orden TO fila_guardia, fila_worker;
GRANT EXECUTE ON FUNCTION fila.lagares(text), fila.lagares_por_defecto(), fila._vencer_numeros(),
    fila.cupo_organica(text)
    TO fila_guardia, fila_worker;

-- Integración Oracle (Suite publica en la DMZ): órdenes de compra.
GRANT EXECUTE ON FUNCTION fila.cargar_ordenes_compra(integer, jsonb, text, text) TO consulta_publicador;

COMMIT;
