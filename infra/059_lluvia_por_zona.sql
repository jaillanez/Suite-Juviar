-- DMZ: lluvia por zona y pedido del productor por el bot.
--
--   1. Zonas. La bodega le pone a mano a cada productor su zona (departamento de San Juan) en
--      Gestión (fila.zona_productor). La lista de zonas está en Parámetros
--      (fila.parametro_lluvia_general.zonas), con los departamentos de siempre por defecto. Un
--      productor sin fila en fila.zona_productor está «Sin zona».
--   2. Lluvia por zona. Además del «Día de lluvia» de toda la planta, la bodega elige planta, día
--      y una o más zonas: se mueven sólo los turnos de los productores de esas zonas que todavía
--      no entraron. Misma vista previa, mismo cupo, mismo «Deshacer» y mismo «Confirmo» / «No
--      puedo» (fila.reprogramar_lluvia_zona; el día entero sigue con fila.reprogramar_lluvia).
--   3. Pedido del productor. Desde el bot, el productor pide correr por lluvia uno o todos sus
--      turnos que todavía no entraron. La base los pasa al primer día hábil (sin domingos) con
--      lugar en la misma planta, dentro de los días de Parámetros; si no hay lugar, el turno se
--      suspende y queda «Para reasignar» (fila.bot_correr_por_lluvia). Los límites (si está
--      habilitado, hasta qué hora se puede correr el turno de hoy y cuántos pedidos por
--      temporada) están en Parámetros. La bodega los ve en Gestión → «Pedidos de productores»,
--      donde puede marcarlos como vistos, volverlos a su día o pasarlos a otro día.
--
-- Cada movimiento queda en fila.reprogramacion (origen bodega | zona | productor). «Deshacer
-- sólo la última» ahora vale para las de la bodega (día entero y por zona); las de los
-- productores se deshacen una por una. Al mover un turno se anulan sus números de orden
-- vigentes: eran para el día de antes.
--
-- No hay plantillas nuevas: los avisos reutilizan turno_reprogramado_lluvia,
-- turno_suspendido_lluvia y reprogramacion_anulada (infra/051).
--
-- Sólo la DMZ. Se aplica con el rol administrador ANTES de instalar la versión nueva (el código
-- anterior sigue andando con esto aplicado: las funciones de antes mantienen su firma).
-- Transaccional e idempotente.

BEGIN;

-- ==========================================================================================
-- Tablas
-- ==========================================================================================

-- Una sola fila, editable desde Gestión → Turnos de cosecha → Lluvia y avisos → Parámetros.
CREATE TABLE IF NOT EXISTS fila.parametro_lluvia_general (
    id integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    -- Las zonas que se le pueden poner a un productor.
    zonas text[] NOT NULL DEFAULT '{Sarmiento,Albardón,Pocito,25 de Mayo,Caucete,San Martín,Angaco,9 de Julio,Rawson,Chimbas,Santa Lucía,Rivadavia,Ullum,Zonda,Calingasta,Jáchal,Iglesia,Valle Fértil}'
        CHECK (cardinality(zonas) BETWEEN 1 AND 60),
    -- El productor puede pedir por el bot que le corran los turnos por lluvia.
    pedido_habilitado boolean NOT NULL DEFAULT true,
    -- Cuántos días hábiles (sin domingos) después del turno se busca lugar.
    dias_busqueda integer NOT NULL DEFAULT 6 CHECK (dias_busqueda BETWEEN 1 AND 30),
    -- El turno de hoy también se puede correr, hasta esa hora (de San Juan, sin incluirla).
    permite_hoy boolean NOT NULL DEFAULT true,
    hora_limite_hoy integer NOT NULL DEFAULT 10 CHECK (hora_limite_hoy BETWEEN 1 AND 24),
    -- Cuántos pedidos puede hacer cada productor por temporada (0: ninguno).
    pedidos_por_temporada integer NOT NULL DEFAULT 3 CHECK (pedidos_por_temporada BETWEEN 0 AND 50),
    actualizado_por text,
    actualizado_en timestamptz NOT NULL DEFAULT now()
);
INSERT INTO fila.parametro_lluvia_general (id) VALUES (1) ON CONFLICT DO NOTHING;

-- La zona de cada productor. Aparte de fila.productor porque esa tabla la reescribe la
-- publicación desde Suite.
CREATE TABLE IF NOT EXISTS fila.zona_productor (
    clientecuit text PRIMARY KEY CHECK (clientecuit ~ '^[0-9]{11}$'),
    zona text NOT NULL CHECK (char_length(zona) BETWEEN 2 AND 40),
    actualizado_por text NOT NULL,
    actualizado_en timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_zona_productor_zona ON fila.zona_productor (lower(zona));

ALTER TABLE fila.reprogramacion ADD COLUMN IF NOT EXISTS origen text NOT NULL DEFAULT 'bodega';
DO $$ BEGIN
    ALTER TABLE fila.reprogramacion ADD CONSTRAINT reprogramacion_origen_check
        CHECK (origen IN ('bodega', 'zona', 'productor'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
ALTER TABLE fila.reprogramacion ADD COLUMN IF NOT EXISTS zonas text[];          -- origen zona
ALTER TABLE fila.reprogramacion ADD COLUMN IF NOT EXISTS clientecuit text;      -- origen productor
ALTER TABLE fila.reprogramacion ADD COLUMN IF NOT EXISTS pedido uuid;           -- el pedido del bot
ALTER TABLE fila.reprogramacion ADD COLUMN IF NOT EXISTS revisada_por text;     -- la bodega lo vio
ALTER TABLE fila.reprogramacion ADD COLUMN IF NOT EXISTS revisada_en timestamptz;
DO $$ BEGIN
    ALTER TABLE fila.reprogramacion ADD CONSTRAINT reprogramacion_origen_datos_check CHECK (
        (origen = 'zona') = (zonas IS NOT NULL)
        AND (origen = 'productor') = (clientecuit IS NOT NULL AND pedido IS NOT NULL)
        AND (revisada_en IS NULL) = (revisada_por IS NULL));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
CREATE INDEX IF NOT EXISTS ix_reprogramacion_pedido ON fila.reprogramacion (pedido) WHERE pedido IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_reprogramacion_productor ON fila.reprogramacion (clientecuit, creada_en)
    WHERE origen = 'productor';

-- La bodega pasó a otro día un turno que había corrido el productor.
ALTER TABLE fila.reprogramacion_turno ADD COLUMN IF NOT EXISTS cambiada_por text;
ALTER TABLE fila.reprogramacion_turno ADD COLUMN IF NOT EXISTS cambiada_en timestamptz;


-- ==========================================================================================
-- Ayudas
-- ==========================================================================================

-- Capacidad de un día en una planta: la propia del día o la de siempre (NULL: sin definir).
CREATE OR REPLACE FUNCTION fila._capacidad_dia(p_sede text, p_dia date) RETURNS bigint
LANGUAGE sql STABLE SET search_path = fila, pg_temp AS $$
    SELECT COALESCE((SELECT kg_dia FROM fila.capacidad WHERE sede = p_sede AND fecha = p_dia),
                    (SELECT kg_dia FROM fila.capacidad WHERE sede = p_sede AND fecha IS NULL));
$$;

CREATE OR REPLACE FUNCTION fila._reservado_dia(p_sede text, p_dia date) RETURNS bigint
LANGUAGE sql STABLE SET search_path = fila, pg_temp AS $$
    SELECT COALESCE(sum(camiones::bigint * kg_por_camion), 0) FROM fila.turno
     WHERE sede = p_sede AND fecha = p_dia AND estado = 'activo';
$$;

-- Las zonas pedidas, escritas como en la lista de Parámetros. Error si alguna no está.
CREATE OR REPLACE FUNCTION fila._zonas_validas(p_zonas text[]) RETURNS text[]
LANGUAGE plpgsql STABLE SET search_path = fila, pg_temp AS $$
DECLARE
    v_lista text[];
    v_salida text[];
BEGIN
    SELECT zonas INTO v_lista FROM fila.parametro_lluvia_general WHERE id = 1;
    IF p_zonas IS NULL OR cardinality(p_zonas) = 0 OR cardinality(p_zonas) > 60 THEN
        RAISE EXCEPTION 'elegí al menos una zona' USING ERRCODE = 'P0001';
    END IF;
    IF EXISTS (SELECT 1 FROM unnest(p_zonas) z
                WHERE NOT EXISTS (SELECT 1 FROM unnest(v_lista) l WHERE lower(l) = lower(btrim(z)))) THEN
        RAISE EXCEPTION 'hay una zona que no está en la lista de Parámetros' USING ERRCODE = 'P0001';
    END IF;
    SELECT array_agg(l ORDER BY l) INTO v_salida FROM unnest(v_lista) l
     WHERE EXISTS (SELECT 1 FROM unnest(p_zonas) z WHERE lower(btrim(z)) = lower(l));
    RETURN v_salida;
END $$;

-- ¿Se puede correr hoy un turno de esa fecha? (el de hoy, sólo antes de la hora límite).
CREATE OR REPLACE FUNCTION fila._se_puede_correr(p_fecha date, p_par fila.parametro_lluvia_general)
RETURNS boolean
LANGUAGE sql STABLE SET search_path = fila, pg_temp AS $$
    SELECT p_fecha > fila._hoy()
        OR (p_fecha = fila._hoy() AND p_par.permite_hoy
            AND extract(hour FROM now() AT TIME ZONE 'America/Argentina/San_Juan') < p_par.hora_limite_hoy);
$$;

-- Pedidos del productor por lluvia en la temporada en curso (los deshechos por la bodega no cuentan).
CREATE OR REPLACE FUNCTION fila._pedidos_lluvia_usados(p_cuit text) RETURNS integer
LANGUAGE sql STABLE SET search_path = fila, pg_temp AS $$
    SELECT count(DISTINCT pedido)::integer FROM fila.reprogramacion
     WHERE origen = 'productor' AND clientecuit = p_cuit AND deshecha_en IS NULL
       AND creada_en >= make_date(fila._temporada_oferta() - 1, 6, 1)::timestamp
                        AT TIME ZONE 'America/Argentina/San_Juan';
$$;

-- Los números de orden vigentes de un turno que cambió de día ya no sirven.
CREATE OR REPLACE FUNCTION fila._anular_numeros(p_turnos bigint[]) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v_n integer;
BEGIN
    UPDATE fila.numero_orden SET estado = 'anulado' WHERE turno_id = ANY(p_turnos) AND estado = 'vigente';
    GET DIAGNOSTICS v_n = ROW_COUNT;
    RETURN v_n;
END $$;


-- ==========================================================================================
-- Parámetros y zonas
-- ==========================================================================================

CREATE OR REPLACE FUNCTION fila.fijar_parametro_lluvia_general(
    p_zonas text[], p_habilitado boolean, p_dias integer, p_permite_hoy boolean, p_hora integer,
    p_pedidos integer, p_actor text
) RETURNS fila.parametro_lluvia_general
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v fila.parametro_lluvia_general;
    v_zonas text[];
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién hace el cambio' USING ERRCODE = 'P0001';
    END IF;
    -- Sin espacios de más y sin repetidas (sin importar mayúsculas), en el orden en que vienen.
    SELECT array_agg(z ORDER BY n) INTO v_zonas FROM (
        SELECT DISTINCT ON (lower(regexp_replace(btrim(x), '\s+', ' ', 'g')))
               regexp_replace(btrim(x), '\s+', ' ', 'g') AS z, n
          FROM unnest(p_zonas) WITH ORDINALITY AS u(x, n)
         WHERE btrim(x) <> ''
         ORDER BY lower(regexp_replace(btrim(x), '\s+', ' ', 'g')), n) d;
    IF v_zonas IS NULL OR cardinality(v_zonas) > 60
       OR EXISTS (SELECT 1 FROM unnest(v_zonas) z WHERE char_length(z) NOT BETWEEN 2 AND 40) THEN
        RAISE EXCEPTION 'cargá entre 1 y 60 zonas, de 2 a 40 letras cada una' USING ERRCODE = 'P0001';
    END IF;
    IF p_dias IS NULL OR p_dias NOT BETWEEN 1 AND 30 THEN
        RAISE EXCEPTION 'los días para buscar lugar tienen que ir de 1 a 30' USING ERRCODE = 'P0001';
    END IF;
    IF p_hora IS NULL OR p_hora NOT BETWEEN 1 AND 24 THEN
        RAISE EXCEPTION 'la hora límite tiene que ir de 1 a 24' USING ERRCODE = 'P0001';
    END IF;
    IF p_pedidos IS NULL OR p_pedidos NOT BETWEEN 0 AND 50 THEN
        RAISE EXCEPTION 'los pedidos por temporada tienen que ir de 0 a 50' USING ERRCODE = 'P0001';
    END IF;
    UPDATE fila.parametro_lluvia_general
       SET zonas = v_zonas, pedido_habilitado = COALESCE(p_habilitado, false), dias_busqueda = p_dias,
           permite_hoy = COALESCE(p_permite_hoy, false), hora_limite_hoy = p_hora,
           pedidos_por_temporada = p_pedidos, actualizado_por = left(btrim(p_actor), 100), actualizado_en = now()
     WHERE id = 1 RETURNING * INTO v;
    INSERT INTO fila.evento (tipo, actor, detalle)
    VALUES ('parametro_lluvia_general', v.actualizado_por, to_jsonb(v));
    RETURN v;
END $$;

-- Pone (o saca, con p_zona NULL) la zona de uno o varios productores. Devuelve cuántos cambió.
CREATE OR REPLACE FUNCTION fila.fijar_zona_productores(p_cuits text[], p_zona text, p_actor text)
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_actor text := left(btrim(p_actor), 100);
    v_zona text;
    v_n integer;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién hace el cambio' USING ERRCODE = 'P0001';
    END IF;
    IF p_cuits IS NULL OR cardinality(p_cuits) NOT BETWEEN 1 AND 2000 THEN
        RAISE EXCEPTION 'elegí entre 1 y 2000 productores' USING ERRCODE = 'P0001';
    END IF;
    IF EXISTS (SELECT 1 FROM unnest(p_cuits) c WHERE c IS NULL OR c !~ '^[0-9]{11}$') THEN
        RAISE EXCEPTION 'cada CUIT tiene que tener 11 números' USING ERRCODE = 'P0001';
    END IF;
    IF p_zona IS NULL OR btrim(p_zona) = '' THEN
        DELETE FROM fila.zona_productor WHERE clientecuit = ANY(p_cuits);
        GET DIAGNOSTICS v_n = ROW_COUNT;
    ELSE
        v_zona := (fila._zonas_validas(ARRAY[p_zona]))[1];
        INSERT INTO fila.zona_productor AS z (clientecuit, zona, actualizado_por, actualizado_en)
        SELECT DISTINCT c, v_zona, v_actor, now() FROM unnest(p_cuits) c
        ON CONFLICT (clientecuit) DO UPDATE SET zona = EXCLUDED.zona,
            actualizado_por = EXCLUDED.actualizado_por, actualizado_en = now()
         WHERE z.zona IS DISTINCT FROM EXCLUDED.zona;
        GET DIAGNOSTICS v_n = ROW_COUNT;
    END IF;
    INSERT INTO fila.evento (tipo, actor, detalle)
    VALUES ('zona_productores', v_actor,
            jsonb_build_object('zona', v_zona, 'productores', cardinality(p_cuits), 'cambiados', v_n));
    RETURN v_n;
END $$;


-- ==========================================================================================
-- Lluvia de la bodega: día entero o por zona
-- ==========================================================================================

-- El cuerpo de fila.reprogramar_lluvia (infra/051), con un filtro de zonas: con p_zonas NULL son
-- todos los turnos del día; con zonas, sólo los de los productores de esas zonas. La base sigue
-- comprobando que los turnos sean exactamente los que hoy se pueden mover y que ningún día se
-- pase de su capacidad.
CREATE OR REPLACE FUNCTION fila._reprogramar_lluvia(
    p_sede text, p_fecha date, p_zonas text[], p_turnos bigint[], p_fechas date[], p_actor text
) RETURNS fila.reprogramacion
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_hoy date := fila._hoy();
    v_actor text := left(btrim(p_actor), 100);
    v_par fila.parametro_lluvia;
    v_rep fila.reprogramacion;
    v_conf fila.confirmacion;
    v_zonas text[];
    v_movibles bigint[];
    v_dia date;
    v_cap bigint;
    v_res bigint;
    v_suma bigint;
    v_cuit text;
    v_productor text;
    v_bodega text := fila._nombre_bodega(p_sede);
    v_nuevas date[];
    v_ids bigint[];
    i integer;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién reprograma' USING ERRCODE = 'P0001';
    END IF;
    IF p_sede IS NULL OR p_sede !~ '^[a-z0-9_-]{2,30}$' THEN
        RAISE EXCEPTION 'bodega inválida' USING ERRCODE = 'P0001';
    END IF;
    IF p_fecha IS NULL OR p_fecha < v_hoy OR p_fecha > v_hoy + 365 THEN
        RAISE EXCEPTION 'el día de lluvia tiene que ser de hoy en adelante' USING ERRCODE = 'P0001';
    END IF;
    IF p_zonas IS NOT NULL THEN
        v_zonas := fila._zonas_validas(p_zonas);
    END IF;
    IF p_turnos IS NULL OR cardinality(p_turnos) = 0 OR cardinality(p_turnos) <> COALESCE(cardinality(p_fechas), 0) THEN
        RAISE EXCEPTION 'no hay turnos para mover ese día' USING ERRCODE = 'P0001';
    END IF;
    IF (SELECT count(DISTINCT x) FROM unnest(p_turnos) x) <> cardinality(p_turnos) THEN
        RAISE EXCEPTION 'hay turnos repetidos' USING ERRCODE = 'P0001';
    END IF;
    SELECT * INTO v_par FROM fila.parametro_lluvia WHERE sede = p_sede;
    IF NOT FOUND THEN
        v_par := ROW(p_sede, 'repartir', 6, 'por defecto', now())::fila.parametro_lluvia;
    END IF;

    -- Mismo orden de bloqueo que las reservas (fila.capacidad) y una reprogramación a la vez.
    PERFORM pg_advisory_xact_lock(hashtext('fila.lluvia:' || p_sede));
    PERFORM 1 FROM fila.capacidad WHERE sede = p_sede FOR UPDATE;
    SELECT COALESCE(array_agg(id ORDER BY id), '{}') INTO v_movibles FROM (
        SELECT t.id FROM fila.turno t
         WHERE t.sede = p_sede AND t.fecha = p_fecha AND t.estado = 'activo' AND t.camiones_usados = 0
           AND (v_zonas IS NULL OR EXISTS (
                SELECT 1 FROM fila.zona_productor z
                 WHERE z.clientecuit = t.clientecuit AND lower(z.zona) = ANY(
                       SELECT lower(x) FROM unnest(v_zonas) x)))
         FOR UPDATE OF t) t;
    IF v_movibles <> (SELECT array_agg(x ORDER BY x) FROM unnest(p_turnos) x) THEN
        RAISE EXCEPTION 'el calendario de ese día cambió: volvé a calcular la vista previa' USING ERRCODE = 'P0001';
    END IF;

    FOR i IN 1 .. cardinality(p_fechas) LOOP
        v_dia := p_fechas[i];
        CONTINUE WHEN v_dia IS NULL;
        IF v_dia <= p_fecha OR extract(isodow FROM v_dia) = 7 THEN
            RAISE EXCEPTION 'los días nuevos tienen que ser posteriores al de lluvia y no domingos' USING ERRCODE = 'P0001';
        END IF;
        IF (SELECT count(*) FROM generate_series(p_fecha + 1, v_dia, interval '1 day') d
             WHERE extract(isodow FROM d) <> 7) > v_par.dias_maximos THEN
            RAISE EXCEPTION 'un turno quedó a más de % días hábiles del de lluvia', v_par.dias_maximos USING ERRCODE = 'P0001';
        END IF;
    END LOOP;
    FOR v_dia IN SELECT DISTINCT x FROM unnest(p_fechas) x WHERE x IS NOT NULL LOOP
        v_cap := fila._capacidad_dia(p_sede, v_dia);
        IF v_cap IS NULL THEN
            RAISE EXCEPTION 'la bodega todavía no definió capacidad para esa sede' USING ERRCODE = 'P0001';
        END IF;
        v_res := fila._reservado_dia(p_sede, v_dia);
        SELECT COALESCE(sum(t.camiones::bigint * t.kg_por_camion), 0) INTO v_suma
          FROM unnest(p_turnos, p_fechas) AS u(turno, fecha) JOIN fila.turno t ON t.id = u.turno
         WHERE u.fecha = v_dia;
        IF v_res + v_suma > v_cap THEN
            RAISE EXCEPTION 'el % no tiene cupo para esos turnos', fila._dia_largo(v_dia) USING ERRCODE = 'P0001';
        END IF;
    END LOOP;

    INSERT INTO fila.reprogramacion (sede, fecha, estrategia, dias_maximos, creada_por, origen, zonas)
    VALUES (p_sede, p_fecha, v_par.estrategia, v_par.dias_maximos, v_actor,
            CASE WHEN v_zonas IS NULL THEN 'bodega' ELSE 'zona' END, v_zonas)
    RETURNING * INTO v_rep;
    INSERT INTO fila.reprogramacion_turno (reprogramacion_id, turno_id, orden, fecha_original, fecha_nueva)
    SELECT v_rep.id, u.turno, u.n, p_fecha, u.fecha
      FROM unnest(p_turnos, p_fechas) WITH ORDINALITY AS u(turno, fecha, n);

    UPDATE fila.turno t SET fecha = r.fecha_nueva
      FROM fila.reprogramacion_turno r
     WHERE r.reprogramacion_id = v_rep.id AND r.turno_id = t.id AND r.fecha_nueva IS NOT NULL;
    UPDATE fila.turno t SET estado = 'cancelado'
      FROM fila.reprogramacion_turno r
     WHERE r.reprogramacion_id = v_rep.id AND r.turno_id = t.id AND r.fecha_nueva IS NULL;
    PERFORM fila._anular_numeros(p_turnos);
    INSERT INTO fila.evento (turno_id, tipo, actor, motivo, detalle)
    SELECT r.turno_id,
           CASE WHEN r.fecha_nueva IS NULL THEN 'turno_suspendido_lluvia' ELSE 'turno_reprogramado_lluvia' END,
           v_actor, 'lluvia',
           jsonb_build_object('reprogramacion', v_rep.id, 'desde', p_fecha, 'hasta', r.fecha_nueva)
      FROM fila.reprogramacion_turno r
     WHERE r.reprogramacion_id = v_rep.id;
    INSERT INTO fila.evento (tipo, actor, motivo, detalle)
    VALUES ('lluvia_reprogramada', v_actor, 'lluvia',
            jsonb_build_object('sede', p_sede, 'fecha', p_fecha, 'reprogramacion', v_rep.id,
                               'estrategia', v_par.estrategia, 'turnos', cardinality(p_turnos), 'zonas', v_zonas,
                               'sin_lugar', (SELECT count(*) FROM unnest(p_fechas) x WHERE x IS NULL)));

    -- Por productor: los que se movieron confirman el día nuevo; los que no entraron quedan
    -- para reasignar y se les avisa que se suspendió.
    FOR v_cuit IN SELECT DISTINCT t.clientecuit FROM fila.turno t WHERE t.id = ANY(p_turnos) LOOP
        SELECT btrim(razonsocial) INTO v_productor FROM fila.productor WHERE clientecuit = v_cuit;
        SELECT array_agg(r.turno_id ORDER BY r.orden), array_agg(r.fecha_nueva ORDER BY r.orden)
          INTO v_ids, v_nuevas
          FROM fila.reprogramacion_turno r JOIN fila.turno t ON t.id = r.turno_id
         WHERE r.reprogramacion_id = v_rep.id AND t.clientecuit = v_cuit AND r.fecha_nueva IS NOT NULL;
        IF v_ids IS NOT NULL THEN
            INSERT INTO fila.confirmacion (sede, clientecuit, motivo, reprogramacion_id, turnos, detalle)
            VALUES (p_sede, v_cuit, 'lluvia', v_rep.id, v_ids,
                    left(format('Por lluvia, del %s al %s', fila._dia_largo(p_fecha), fila._dias_en_palabras(v_nuevas)), 500))
            RETURNING * INTO v_conf;
            UPDATE fila.turno SET confirmacion_id = v_conf.id WHERE id = ANY(v_ids);
            PERFORM fila._avisar_confirmacion(
                v_conf,
                CASE WHEN v_productor IS NOT NULL THEN 'turno_reprogramado_lluvia' END,
                CASE WHEN v_productor IS NOT NULL THEN jsonb_build_array(
                    v_productor, v_bodega, fila._dia_largo(p_fecha), fila._dias_en_palabras(v_nuevas)) END,
                format('Hola, %s. Por la lluvia, la bodega %s pasó tus camiones del %s al %s. '
                       '¿Podés venir? Respondé «Confirmo» o «No puedo».',
                       COALESCE(v_productor, 'productor'), v_bodega, fila._dia_largo(p_fecha),
                       fila._dias_en_palabras(v_nuevas)));
        END IF;
        SELECT array_agg(r.turno_id ORDER BY r.orden) INTO v_ids
          FROM fila.reprogramacion_turno r JOIN fila.turno t ON t.id = r.turno_id
         WHERE r.reprogramacion_id = v_rep.id AND t.clientecuit = v_cuit AND r.fecha_nueva IS NULL;
        IF v_ids IS NOT NULL THEN
            INSERT INTO fila.confirmacion (sede, clientecuit, motivo, reprogramacion_id, turnos, detalle, estado)
            VALUES (p_sede, v_cuit, 'lluvia', v_rep.id, v_ids,
                    format('Por lluvia, el %s no entró en ningún día: hay que reasignarlo', fila._dia_largo(p_fecha)),
                    'sin_lugar')
            RETURNING * INTO v_conf;
            UPDATE fila.turno SET confirmacion_id = v_conf.id WHERE id = ANY(v_ids);
            PERFORM fila._avisar_confirmacion(
                v_conf,
                CASE WHEN v_productor IS NOT NULL THEN 'turno_suspendido_lluvia' END,
                CASE WHEN v_productor IS NOT NULL THEN jsonb_build_array(v_productor, v_bodega, fila._dia_largo(p_fecha)) END,
                format('Hola, %s. Por la lluvia, la bodega %s suspendió tus camiones del %s y en los próximos días '
                       'no hay lugar. La bodega te va a avisar el día nuevo.',
                       COALESCE(v_productor, 'productor'), v_bodega, fila._dia_largo(p_fecha)));
        END IF;
    END LOOP;
    RETURN v_rep;
END $$;

-- Día entero: igual que en infra/051 (misma firma).
CREATE OR REPLACE FUNCTION fila.reprogramar_lluvia(
    p_sede text, p_fecha date, p_turnos bigint[], p_fechas date[], p_actor text
) RETURNS fila.reprogramacion
LANGUAGE sql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    SELECT * FROM fila._reprogramar_lluvia(p_sede, p_fecha, NULL, p_turnos, p_fechas, p_actor);
$$;

-- Sólo los productores de esas zonas.
CREATE OR REPLACE FUNCTION fila.reprogramar_lluvia_zona(
    p_sede text, p_fecha date, p_zonas text[], p_turnos bigint[], p_fechas date[], p_actor text
) RETURNS fila.reprogramacion
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
BEGIN
    IF p_zonas IS NULL OR cardinality(p_zonas) = 0 THEN
        RAISE EXCEPTION 'elegí al menos una zona' USING ERRCODE = 'P0001';
    END IF;
    RETURN fila._reprogramar_lluvia(p_sede, p_fecha, p_zonas, p_turnos, p_fechas, p_actor);
END $$;

-- Como en infra/051, con dos cambios: «sólo la última» cuenta sólo las de la bodega (día entero y
-- por zona), y si la corrió el productor se le avisa a sus celulares que vuelve a su día.
CREATE OR REPLACE FUNCTION fila.deshacer_lluvia(p_id bigint, p_actor text)
RETURNS fila.reprogramacion
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_actor text := left(btrim(p_actor), 100);
    v_rep fila.reprogramacion;
    v_conf fila.confirmacion;
    v_productor text;
    v_bodega text;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién deshace' USING ERRCODE = 'P0001';
    END IF;
    SELECT * INTO v_rep FROM fila.reprogramacion WHERE id = p_id FOR UPDATE;
    IF v_rep.id IS NULL OR v_rep.deshecha_en IS NOT NULL THEN
        RAISE EXCEPTION 'esa reprogramación no existe o ya se deshizo' USING ERRCODE = 'P0001';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('fila.lluvia:' || v_rep.sede));
    IF v_rep.origen <> 'productor' AND EXISTS (
        SELECT 1 FROM fila.reprogramacion
         WHERE sede = v_rep.sede AND deshecha_en IS NULL AND id > v_rep.id AND origen <> 'productor') THEN
        RAISE EXCEPTION 'sólo se puede deshacer la última reprogramación por lluvia' USING ERRCODE = 'P0001';
    END IF;
    IF v_rep.fecha < fila._hoy() THEN
        RAISE EXCEPTION 'el día de lluvia ya pasó: no se puede deshacer' USING ERRCODE = 'P0001';
    END IF;
    PERFORM 1 FROM fila.turno t JOIN fila.reprogramacion_turno r ON r.turno_id = t.id
     WHERE r.reprogramacion_id = v_rep.id FOR UPDATE OF t;
    IF EXISTS (SELECT 1 FROM fila.turno t JOIN fila.reprogramacion_turno r ON r.turno_id = t.id
                WHERE r.reprogramacion_id = v_rep.id AND t.camiones_usados > 0) THEN
        RAISE EXCEPTION 'ya llegaron camiones de un turno movido: no se puede deshacer' USING ERRCODE = 'P0001';
    END IF;

    PERFORM fila._anular_numeros(ARRAY(
        SELECT r.turno_id FROM fila.reprogramacion_turno r JOIN fila.turno t ON t.id = r.turno_id
         WHERE r.reprogramacion_id = v_rep.id AND r.fecha_nueva IS NOT NULL AND t.fecha = r.fecha_nueva));
    UPDATE fila.turno t SET fecha = r.fecha_original
      FROM fila.reprogramacion_turno r
     WHERE r.reprogramacion_id = v_rep.id AND r.turno_id = t.id AND r.fecha_nueva IS NOT NULL
       AND t.estado = 'activo' AND t.fecha = r.fecha_nueva;
    -- Un turno suspendido que la bodega ya reasignó (lo marcó resuelto) no vuelve.
    UPDATE fila.turno t SET estado = 'activo', fecha = r.fecha_original
      FROM fila.reprogramacion_turno r
     WHERE r.reprogramacion_id = v_rep.id AND r.turno_id = t.id AND r.fecha_nueva IS NULL
       AND t.estado = 'cancelado'
       AND NOT EXISTS (SELECT 1 FROM fila.confirmacion c
                        WHERE c.reprogramacion_id = v_rep.id AND r.turno_id = ANY(c.turnos)
                          AND c.resuelta_en IS NOT NULL);
    INSERT INTO fila.evento (turno_id, tipo, actor, motivo, detalle)
    SELECT r.turno_id, 'turno_lluvia_deshecho', v_actor, 'lluvia',
           jsonb_build_object('reprogramacion', v_rep.id, 'vuelve_a', r.fecha_original)
      FROM fila.reprogramacion_turno r WHERE r.reprogramacion_id = v_rep.id;

    UPDATE fila.reprogramacion SET deshecha_en = now(), deshecha_por = v_actor,
           revisada_en = COALESCE(revisada_en, now()), revisada_por = COALESCE(revisada_por, v_actor)
     WHERE id = v_rep.id RETURNING * INTO v_rep;
    INSERT INTO fila.evento (tipo, actor, motivo, detalle)
    VALUES ('lluvia_deshecha', v_actor, 'lluvia',
            jsonb_build_object('sede', v_rep.sede, 'fecha', v_rep.fecha, 'reprogramacion', v_rep.id,
                               'origen', v_rep.origen));

    PERFORM fila._anular_avisos(
        ARRAY(SELECT id FROM fila.confirmacion WHERE reprogramacion_id = v_rep.id),
        'no salió: se deshizo la reprogramación por lluvia');
    v_bodega := fila._nombre_bodega(v_rep.sede);
    IF v_rep.origen = 'productor' THEN
        -- Lo pidió el productor por el bot: se avisa a sus celulares que vuelve a su día.
        SELECT btrim(razonsocial) INTO v_productor FROM fila.productor WHERE clientecuit = v_rep.clientecuit;
        INSERT INTO fila.aviso_productor (telefono, texto, plantilla, parametros)
        SELECT DISTINCT tp.telefono,
               format('Hola, %s. La bodega %s dejó sin efecto el cambio por lluvia: tus camiones vuelven al %s. '
                      'Lo ves en «Mis turnos».', COALESCE(v_productor, 'productor'), v_bodega,
                      fila._dia_largo(v_rep.fecha)),
               CASE WHEN v_productor IS NOT NULL THEN 'reprogramacion_anulada' END,
               CASE WHEN v_productor IS NOT NULL THEN
                   jsonb_build_array(v_productor, v_bodega, fila._dia_largo(v_rep.fecha)) END
          FROM consulta.telefono_productor tp
         WHERE tp.clientecuit = v_rep.clientecuit AND tp.activo AND tp.telefono ~ '^[0-9]{8,20}$'
           AND 'pedir_turnos' = ANY(tp.tareas);
    ELSE
        -- A quien ya le llegó el aviso del cambio, que vuelve a su día.
        FOR v_conf IN SELECT * FROM fila.confirmacion WHERE reprogramacion_id = v_rep.id LOOP
            SELECT btrim(razonsocial) INTO v_productor FROM fila.productor WHERE clientecuit = v_conf.clientecuit;
            INSERT INTO fila.aviso_productor (telefono, texto, plantilla, parametros, confirmacion_id)
            SELECT DISTINCT a.telefono,
                   format('Hola, %s. La bodega %s dejó sin efecto el cambio por lluvia: tus camiones vuelven al %s. '
                          'Lo ves en «Mis turnos».', COALESCE(v_productor, 'productor'), v_bodega,
                          fila._dia_largo(v_rep.fecha)),
                   CASE WHEN v_productor IS NOT NULL THEN 'reprogramacion_anulada' END,
                   CASE WHEN v_productor IS NOT NULL THEN
                       jsonb_build_array(v_productor, v_bodega, fila._dia_largo(v_rep.fecha)) END,
                   v_conf.id
              FROM fila.aviso_productor a
             WHERE a.confirmacion_id = v_conf.id AND a.enviado_en IS NOT NULL;
        END LOOP;
    END IF;
    UPDATE fila.confirmacion SET estado = 'anulada'
     WHERE reprogramacion_id = v_rep.id AND estado <> 'anulada';
    RETURN v_rep;
END $$;


-- ==========================================================================================
-- Pedido del productor por el bot
-- ==========================================================================================

-- Lo que el bot necesita saber antes de ofrecer «Correr por lluvia» a ese celular y cuenta.
CREATE OR REPLACE FUNCTION fila.bot_lluvia_estado(p_telefono text, p_cuit text)
RETURNS TABLE (habilitado boolean, usados integer, maximo integer, permite_hoy boolean,
               hora_limite integer, dias_busqueda integer)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v_par fila.parametro_lluvia_general;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM consulta.telefono_productor tp
                    WHERE tp.telefono = p_telefono AND tp.clientecuit = p_cuit AND tp.activo
                      AND 'pedir_turnos' = ANY(tp.tareas)) THEN
        RETURN;
    END IF;
    SELECT * INTO v_par FROM fila.parametro_lluvia_general WHERE id = 1;
    RETURN QUERY SELECT v_par.pedido_habilitado, fila._pedidos_lluvia_usados(p_cuit), v_par.pedidos_por_temporada,
                        v_par.permite_hoy, v_par.hora_limite_hoy, v_par.dias_busqueda;
END $$;

-- Los turnos de ese productor que se pueden correr ahora: activos, sin camiones descargados, de
-- mañana en adelante (o de hoy, antes de la hora límite).
CREATE OR REPLACE FUNCTION fila.bot_turnos_lluvia(p_telefono text, p_cuit text)
RETURNS TABLE (turno_id bigint, sede text, fecha date, camiones integer, kg_por_camion integer, organica boolean)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v_par fila.parametro_lluvia_general;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM consulta.telefono_productor tp
                    WHERE tp.telefono = p_telefono AND tp.clientecuit = p_cuit AND tp.activo
                      AND 'pedir_turnos' = ANY(tp.tareas)) THEN
        RETURN;
    END IF;
    SELECT * INTO v_par FROM fila.parametro_lluvia_general WHERE id = 1;
    IF NOT v_par.pedido_habilitado THEN
        RETURN;
    END IF;
    RETURN QUERY
        SELECT t.id, t.sede, t.fecha, t.camiones, t.kg_por_camion, t.declara_organica
          FROM fila.turno t
         WHERE t.clientecuit = p_cuit AND t.estado = 'activo' AND t.camiones_usados = 0
           AND t.fecha >= fila._hoy() AND fila._se_puede_correr(t.fecha, v_par)
         ORDER BY t.fecha, t.sede, t.id
         LIMIT 20;
END $$;

-- El productor pide correr por lluvia esos turnos. Cada uno pasa al primer día hábil siguiente
-- (sin domingos) con lugar en su planta, dentro de los días de Parámetros, primero la orgánica y
-- después en el orden en que se anotaron; si no hay lugar, se suspende y queda «Para reasignar».
-- Queda una reprogramación (origen productor) por planta y día. Reintentar el mismo pedido
-- devuelve lo mismo.
CREATE OR REPLACE FUNCTION fila.bot_correr_por_lluvia(
    p_pedido uuid, p_telefono text, p_cuit text, p_turnos bigint[]
) RETURNS TABLE (turno_id bigint, sede text, fecha_original date, fecha_nueva date, numeros_anulados integer)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_par fila.parametro_lluvia_general;
    v_actor text := 'whatsapp:' || p_telefono;
    v_sede text;
    v_grupo record;
    v_turno fila.turno;
    v_rep fila.reprogramacion;
    v_conf fila.confirmacion;
    v_dia date;
    v_destino date;
    v_contados integer;
    v_cap bigint;
    v_kg bigint;
    v_n integer;
    v_sin_lugar bigint[];
    v_anulados jsonb := '{}';
BEGIN
    IF p_pedido IS NULL OR p_telefono IS NULL OR p_cuit IS NULL OR NOT EXISTS (
        SELECT 1 FROM consulta.telefono_productor tp
         WHERE tp.telefono = p_telefono AND tp.clientecuit = p_cuit AND tp.activo
           AND 'pedir_turnos' = ANY(tp.tareas)) THEN
        RAISE EXCEPTION 'este celular no puede manejar los turnos de esa cuenta' USING ERRCODE = 'P0001';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('fila.pedido_lluvia:' || p_pedido::text));
    IF EXISTS (SELECT 1 FROM fila.reprogramacion r WHERE r.pedido = p_pedido) THEN
        IF EXISTS (SELECT 1 FROM fila.reprogramacion r WHERE r.pedido = p_pedido AND r.clientecuit <> p_cuit) THEN
            RAISE EXCEPTION 'ese pedido no es de esta cuenta' USING ERRCODE = 'P0001';
        END IF;
        RETURN QUERY
            SELECT rt.turno_id, r.sede, rt.fecha_original, rt.fecha_nueva, 0
              FROM fila.reprogramacion r JOIN fila.reprogramacion_turno rt ON rt.reprogramacion_id = r.id
             WHERE r.pedido = p_pedido ORDER BY rt.fecha_original, r.sede, rt.orden;
        RETURN;
    END IF;
    SELECT * INTO v_par FROM fila.parametro_lluvia_general WHERE id = 1;
    IF NOT v_par.pedido_habilitado THEN
        RAISE EXCEPTION 'la bodega no está tomando pedidos por lluvia por acá: llamá a la bodega' USING ERRCODE = 'P0001';
    END IF;
    IF p_turnos IS NULL OR cardinality(p_turnos) NOT BETWEEN 1 AND 20
       OR (SELECT count(DISTINCT x) FROM unnest(p_turnos) x) <> cardinality(p_turnos) THEN
        RAISE EXCEPTION 'elegí entre 1 y 20 turnos' USING ERRCODE = 'P0001';
    END IF;
    -- Un pedido a la vez por productor (para contar bien el tope).
    PERFORM pg_advisory_xact_lock(hashtext('fila.pedido_lluvia_cuit:' || p_cuit));
    IF fila._pedidos_lluvia_usados(p_cuit) >= v_par.pedidos_por_temporada THEN
        RAISE EXCEPTION 'ya usaste los % pedidos por lluvia de esta temporada: llamá a la bodega',
            v_par.pedidos_por_temporada USING ERRCODE = 'P0001';
    END IF;
    IF (SELECT count(*) FROM fila.turno t WHERE t.id = ANY(p_turnos) AND t.clientecuit = p_cuit)
       <> cardinality(p_turnos) THEN
        RAISE EXCEPTION 'ese turno no es de esta cuenta' USING ERRCODE = 'P0001';
    END IF;

    -- Mismo orden de bloqueo que la lluvia de la bodega: la planta, su capacidad y los turnos.
    FOR v_sede IN SELECT DISTINCT t.sede FROM fila.turno t WHERE t.id = ANY(p_turnos) ORDER BY 1 LOOP
        PERFORM pg_advisory_xact_lock(hashtext('fila.lluvia:' || v_sede));
        PERFORM 1 FROM fila.capacidad c WHERE c.sede = v_sede FOR UPDATE;
    END LOOP;
    PERFORM 1 FROM fila.turno t WHERE t.id = ANY(p_turnos) ORDER BY t.id FOR UPDATE;
    IF EXISTS (SELECT 1 FROM fila.turno t WHERE t.id = ANY(p_turnos)
                AND (t.estado <> 'activo' OR t.camiones_usados > 0 OR t.fecha < fila._hoy()
                     OR NOT fila._se_puede_correr(t.fecha, v_par))) THEN
        RAISE EXCEPTION 'ese turno ya no se puede correr: ya pasó la hora, ya entró algún camión o se canceló'
            USING ERRCODE = 'P0001';
    END IF;

    FOR v_grupo IN SELECT t.sede AS sede, t.fecha AS fecha FROM fila.turno t WHERE t.id = ANY(p_turnos)
                    GROUP BY t.sede, t.fecha ORDER BY t.fecha, t.sede LOOP
        INSERT INTO fila.reprogramacion (sede, fecha, estrategia, dias_maximos, creada_por, origen, clientecuit, pedido)
        VALUES (v_grupo.sede, v_grupo.fecha, 'repartir', v_par.dias_busqueda, v_actor, 'productor', p_cuit, p_pedido)
        RETURNING * INTO v_rep;
        v_n := 0;
        v_sin_lugar := '{}';
        FOR v_turno IN SELECT * FROM fila.turno t
                        WHERE t.id = ANY(p_turnos) AND t.sede = v_grupo.sede AND t.fecha = v_grupo.fecha
                        ORDER BY t.declara_organica DESC, t.creado_en, t.id LOOP
            v_n := v_n + 1;
            v_kg := v_turno.camiones::bigint * v_turno.kg_por_camion;
            v_destino := NULL;
            v_dia := v_grupo.fecha;
            v_contados := 0;
            WHILE v_contados < v_par.dias_busqueda LOOP
                v_dia := v_dia + 1;
                CONTINUE WHEN extract(isodow FROM v_dia) = 7;
                v_contados := v_contados + 1;
                v_cap := fila._capacidad_dia(v_grupo.sede, v_dia);
                IF v_cap IS NOT NULL AND fila._reservado_dia(v_grupo.sede, v_dia) + v_kg <= v_cap THEN
                    v_destino := v_dia;
                    EXIT;
                END IF;
            END LOOP;
            INSERT INTO fila.reprogramacion_turno (reprogramacion_id, turno_id, orden, fecha_original, fecha_nueva)
            VALUES (v_rep.id, v_turno.id, v_n, v_grupo.fecha, v_destino);
            IF v_destino IS NOT NULL THEN
                UPDATE fila.turno SET fecha = v_destino WHERE id = v_turno.id;
            ELSE
                UPDATE fila.turno SET estado = 'cancelado' WHERE id = v_turno.id;
                v_sin_lugar := v_sin_lugar || v_turno.id;
            END IF;
            v_anulados := v_anulados || jsonb_build_object(v_turno.id::text, fila._anular_numeros(ARRAY[v_turno.id]));
            INSERT INTO fila.evento (turno_id, oferta_id, tipo, actor, motivo, detalle)
            VALUES (v_turno.id, v_turno.oferta_id,
                    CASE WHEN v_destino IS NULL THEN 'turno_suspendido_lluvia' ELSE 'turno_corrido_por_productor' END,
                    v_actor, 'lluvia',
                    jsonb_build_object('reprogramacion', v_rep.id, 'desde', v_grupo.fecha, 'hasta', v_destino));
        END LOOP;
        IF cardinality(v_sin_lugar) > 0 THEN
            INSERT INTO fila.confirmacion (sede, clientecuit, motivo, reprogramacion_id, turnos, detalle, estado)
            VALUES (v_grupo.sede, p_cuit, 'lluvia', v_rep.id, v_sin_lugar,
                    format('Pidió correrlo por lluvia; el %s no entró en ningún día: hay que reasignarlo',
                           fila._dia_largo(v_grupo.fecha)),
                    'sin_lugar')
            RETURNING * INTO v_conf;
            UPDATE fila.turno t SET confirmacion_id = v_conf.id WHERE t.id = ANY(v_sin_lugar);
        END IF;
    END LOOP;
    INSERT INTO fila.evento (tipo, actor, motivo, detalle)
    VALUES ('lluvia_pedido_productor', v_actor, 'lluvia',
            jsonb_build_object('pedido', p_pedido, 'clientecuit', p_cuit, 'turnos', cardinality(p_turnos)));
    RETURN QUERY
        SELECT rt.turno_id, r.sede, rt.fecha_original, rt.fecha_nueva,
               COALESCE((v_anulados ->> rt.turno_id::text)::integer, 0)
          FROM fila.reprogramacion r JOIN fila.reprogramacion_turno rt ON rt.reprogramacion_id = r.id
         WHERE r.pedido = p_pedido ORDER BY rt.fecha_original, r.sede, rt.orden;
END $$;


-- ==========================================================================================
-- Gestión: pedidos de los productores
-- ==========================================================================================

-- La bodega ya vio el pedido.
CREATE OR REPLACE FUNCTION fila.revisar_pedido_lluvia(p_id bigint, p_actor text)
RETURNS fila.reprogramacion
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v fila.reprogramacion;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién lo revisa' USING ERRCODE = 'P0001';
    END IF;
    UPDATE fila.reprogramacion SET revisada_en = now(), revisada_por = left(btrim(p_actor), 100)
     WHERE id = p_id AND origen = 'productor' AND revisada_en IS NULL
    RETURNING * INTO v;
    IF v.id IS NULL THEN
        RAISE EXCEPTION 'ese pedido no existe o ya estaba visto' USING ERRCODE = 'P0001';
    END IF;
    RETURN v;
END $$;

-- La bodega pasa a otro día un turno que corrió el productor (sin pasarse del cupo de ese día).
-- Al productor le llega el aviso con «Confirmo» / «No puedo».
CREATE OR REPLACE FUNCTION fila.mover_turno_pedido_lluvia(p_id bigint, p_turno bigint, p_fecha date, p_actor text)
RETURNS fila.reprogramacion_turno
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v_actor text := left(btrim(p_actor), 100);
    v_rep fila.reprogramacion;
    v_rt fila.reprogramacion_turno;
    v_turno fila.turno;
    v_conf fila.confirmacion;
    v_cap bigint;
    v_productor text;
    v_bodega text;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién lo cambia' USING ERRCODE = 'P0001';
    END IF;
    SELECT * INTO v_rep FROM fila.reprogramacion WHERE id = p_id AND origen = 'productor' FOR UPDATE;
    IF v_rep.id IS NULL OR v_rep.deshecha_en IS NOT NULL THEN
        RAISE EXCEPTION 'ese pedido no existe o ya se deshizo' USING ERRCODE = 'P0001';
    END IF;
    IF p_fecha IS NULL OR p_fecha < fila._hoy() OR p_fecha > fila._hoy() + 365 OR extract(isodow FROM p_fecha) = 7 THEN
        RAISE EXCEPTION 'el día nuevo tiene que ser de hoy en adelante y no domingo' USING ERRCODE = 'P0001';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('fila.lluvia:' || v_rep.sede));
    PERFORM 1 FROM fila.capacidad WHERE sede = v_rep.sede FOR UPDATE;
    SELECT * INTO v_rt FROM fila.reprogramacion_turno WHERE reprogramacion_id = v_rep.id AND turno_id = p_turno;
    SELECT * INTO v_turno FROM fila.turno WHERE id = p_turno FOR UPDATE;
    IF v_rt.turno_id IS NULL OR v_rt.fecha_nueva IS NULL OR v_turno.estado <> 'activo'
       OR v_turno.fecha <> v_rt.fecha_nueva OR v_turno.camiones_usados > 0 THEN
        RAISE EXCEPTION 'ese turno ya cambió: actualizá la lista' USING ERRCODE = 'P0001';
    END IF;
    IF p_fecha = v_turno.fecha THEN
        RAISE EXCEPTION 'el turno ya está ese día' USING ERRCODE = 'P0001';
    END IF;
    v_cap := fila._capacidad_dia(v_rep.sede, p_fecha);
    IF v_cap IS NULL THEN
        RAISE EXCEPTION 'la bodega todavía no definió capacidad para esa sede' USING ERRCODE = 'P0001';
    END IF;
    IF fila._reservado_dia(v_rep.sede, p_fecha) + v_turno.camiones::bigint * v_turno.kg_por_camion > v_cap THEN
        RAISE EXCEPTION 'el % no tiene cupo para ese turno', fila._dia_largo(p_fecha) USING ERRCODE = 'P0001';
    END IF;
    UPDATE fila.turno SET fecha = p_fecha WHERE id = p_turno;
    PERFORM fila._anular_numeros(ARRAY[p_turno]);
    UPDATE fila.reprogramacion_turno SET fecha_nueva = p_fecha, cambiada_por = v_actor, cambiada_en = now()
     WHERE reprogramacion_id = v_rep.id AND turno_id = p_turno RETURNING * INTO v_rt;
    UPDATE fila.reprogramacion SET revisada_en = COALESCE(revisada_en, now()), revisada_por = COALESCE(revisada_por, v_actor)
     WHERE id = v_rep.id;
    INSERT INTO fila.evento (turno_id, oferta_id, tipo, actor, motivo, detalle)
    VALUES (p_turno, v_turno.oferta_id, 'turno_reprogramado_lluvia', v_actor, 'lluvia',
            jsonb_build_object('reprogramacion', v_rep.id, 'desde', v_turno.fecha, 'hasta', p_fecha));

    -- Una confirmación nueva por este cambio; la anterior de ese turno (si había) queda anulada.
    UPDATE fila.confirmacion SET estado = 'anulada'
     WHERE reprogramacion_id = v_rep.id AND p_turno = ANY(turnos) AND estado IN ('pendiente', 'confirmado', 'no_puede');
    v_bodega := fila._nombre_bodega(v_rep.sede);
    SELECT btrim(razonsocial) INTO v_productor FROM fila.productor WHERE clientecuit = v_turno.clientecuit;
    INSERT INTO fila.confirmacion (sede, clientecuit, motivo, reprogramacion_id, turnos, detalle)
    VALUES (v_rep.sede, v_turno.clientecuit, 'lluvia', v_rep.id, ARRAY[p_turno],
            left(format('Por lluvia, del %s al %s (lo cambió la bodega)', fila._dia_largo(v_rt.fecha_original),
                        fila._dia_largo(p_fecha)), 500))
    RETURNING * INTO v_conf;
    UPDATE fila.turno SET confirmacion_id = v_conf.id WHERE id = p_turno;
    PERFORM fila._avisar_confirmacion(
        v_conf,
        CASE WHEN v_productor IS NOT NULL THEN 'turno_reprogramado_lluvia' END,
        CASE WHEN v_productor IS NOT NULL THEN jsonb_build_array(
            v_productor, v_bodega, fila._dia_largo(v_rt.fecha_original), fila._dia_largo(p_fecha)) END,
        format('Hola, %s. Por la lluvia, la bodega %s pasó tus camiones del %s al %s. '
               '¿Podés venir? Respondé «Confirmo» o «No puedo».',
               COALESCE(v_productor, 'productor'), v_bodega, fila._dia_largo(v_rt.fecha_original),
               fila._dia_largo(p_fecha)));
    RETURN v_rt;
END $$;


-- ==========================================================================================
-- Permisos
-- ==========================================================================================

REVOKE ALL ON FUNCTION fila._capacidad_dia(text, date), fila._reservado_dia(text, date),
    fila._zonas_validas(text[]), fila._se_puede_correr(date, fila.parametro_lluvia_general),
    fila._pedidos_lluvia_usados(text), fila._anular_numeros(bigint[]),
    fila.fijar_parametro_lluvia_general(text[], boolean, integer, boolean, integer, integer, text),
    fila.fijar_zona_productores(text[], text, text),
    fila._reprogramar_lluvia(text, date, text[], bigint[], date[], text),
    fila.reprogramar_lluvia(text, date, bigint[], date[], text),
    fila.reprogramar_lluvia_zona(text, date, text[], bigint[], date[], text),
    fila.deshacer_lluvia(bigint, text),
    fila.bot_lluvia_estado(text, text), fila.bot_turnos_lluvia(text, text),
    fila.bot_correr_por_lluvia(uuid, text, text, bigint[]),
    fila.revisar_pedido_lluvia(bigint, text), fila.mover_turno_pedido_lluvia(bigint, bigint, date, text)
    FROM PUBLIC;

-- Gestión (rol gestion_tablero): ve todo, cambia sólo con las funciones.
GRANT SELECT ON fila.parametro_lluvia_general, fila.zona_productor TO gestion_tablero;
GRANT EXECUTE ON FUNCTION fila.fijar_parametro_lluvia_general(text[], boolean, integer, boolean, integer, integer, text),
    fila.fijar_zona_productores(text[], text, text),
    fila.reprogramar_lluvia(text, date, bigint[], date[], text),
    fila.reprogramar_lluvia_zona(text, date, text[], bigint[], date[], text),
    fila.deshacer_lluvia(bigint, text),
    fila.revisar_pedido_lluvia(bigint, text), fila.mover_turno_pedido_lluvia(bigint, bigint, date, text)
    TO gestion_tablero;

-- Bot: sólo las tres funciones del pedido (cada una comprueba el celular y la cuenta).
GRANT EXECUTE ON FUNCTION fila.bot_lluvia_estado(text, text), fila.bot_turnos_lluvia(text, text),
    fila.bot_correr_por_lluvia(uuid, text, text, bigint[])
    TO consulta_bot;

COMMIT;
