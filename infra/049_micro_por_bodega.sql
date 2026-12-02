-- DMZ: el aviso del micro de personal se prende o se apaga por bodega (Gestión → Parámetros).
--
--   * fila.micro_bodega: una fila por bodega con el aviso prendido. Sin fila = apagado: ninguna
--     bodega lo tiene hasta que alguien lo prende en Parámetros.
--   * Con el aviso apagado, la consola de la guardia no muestra «Llegó el micro» (recorridos_micro
--     no devuelve nada) y avisar_llegada_micro lo rechaza aunque alguien llame directo a la API.
--   * Los recorridos y el personal asignado no se tocan: al volver a prenderlo, sigue como estaba.
--
-- Gestión no escribe la tabla: usa fila.configurar_micro_bodega, que deja quién y cuándo.
-- Se aplica en la DMZ con el rol administrador ANTES de instalar la versión nueva. Transaccional
-- e idempotente.

BEGIN;

CREATE TABLE IF NOT EXISTS fila.micro_bodega (
    sede text PRIMARY KEY CHECK (sede ~ '^[a-z0-9_-]{2,30}$'),
    activo boolean NOT NULL DEFAULT false,
    actualizado_por text NOT NULL,
    actualizado_en timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION fila.micro_activo(p_sede text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    SELECT COALESCE((SELECT m.activo FROM fila.micro_bodega m WHERE m.sede = p_sede), false)
$$;

CREATE OR REPLACE FUNCTION fila.configurar_micro_bodega(p_sede text, p_activo boolean, p_actor text)
RETURNS fila.micro_bodega
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v fila.micro_bodega;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién hace el cambio' USING ERRCODE = 'P0001';
    END IF;
    IF p_sede IS NULL OR p_sede !~ '^[a-z0-9_-]{2,30}$' THEN
        RAISE EXCEPTION 'bodega inválida' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO fila.micro_bodega (sede, activo, actualizado_por)
    VALUES (p_sede, COALESCE(p_activo, false), left(p_actor, 100))
    ON CONFLICT (sede) DO UPDATE SET activo = EXCLUDED.activo, actualizado_por = EXCLUDED.actualizado_por,
                                     actualizado_en = now()
    RETURNING * INTO v;
    INSERT INTO fila.evento (tipo, actor, detalle)
    VALUES ('micro_bodega', left(p_actor, 100), jsonb_build_object('sede', p_sede, 'activo', v.activo));
    RETURN v;
END $$;

-- La consola de la guardia: sin recorridos (y sin botón) si la bodega no tiene el aviso prendido.
CREATE OR REPLACE FUNCTION fila.recorridos_micro(p_sede text)
RETURNS TABLE(id bigint, nombre text, personas integer, ultimo_aviso_en timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = fila, pg_temp AS $$
    SELECT r.id, r.nombre,
           (SELECT count(*)::int FROM consulta.telefono_personal tp WHERE tp.recorrido_id = r.id AND tp.activo),
           (SELECT max(a.creado_en) FROM fila.aviso_micro a WHERE a.recorrido_id = r.id)
      FROM fila.recorrido_micro r
     WHERE r.sede = p_sede AND r.activo AND fila.micro_activo(p_sede)
     ORDER BY lower(r.nombre)
$$;

CREATE OR REPLACE FUNCTION fila.avisar_llegada_micro(p_recorrido_id bigint, p_sede text, p_guardia text)
RETURNS TABLE(aviso_id bigint, recorrido text, destinatarios integer)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE
    v fila.recorrido_micro;
    v_ultimo timestamptz;
    v_aviso bigint;
    v_n integer;
BEGIN
    IF p_guardia IS NULL OR btrim(p_guardia) = '' THEN
        RAISE EXCEPTION 'falta quién avisa' USING ERRCODE = 'P0001';
    END IF;
    IF NOT fila.micro_activo(p_sede) THEN
        RAISE EXCEPTION 'el aviso del micro no está activo en esta bodega' USING ERRCODE = 'P0001';
    END IF;
    SELECT * INTO v FROM fila.recorrido_micro r WHERE r.id = p_recorrido_id FOR UPDATE;
    IF NOT FOUND OR v.sede <> p_sede OR NOT v.activo THEN
        RAISE EXCEPTION 'ese recorrido no es de esta bodega' USING ERRCODE = 'P0001';
    END IF;
    SELECT max(a.creado_en) INTO v_ultimo FROM fila.aviso_micro a WHERE a.recorrido_id = p_recorrido_id;
    IF v_ultimo > now() - interval '5 minutes' THEN
        RAISE EXCEPTION 'ya se avisó la llegada de ese micro a las %',
            to_char(v_ultimo AT TIME ZONE 'America/Argentina/San_Juan', 'HH24:MI') USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO fila.aviso_micro (recorrido_id, sede, guardia) VALUES (p_recorrido_id, p_sede, left(p_guardia, 100))
    RETURNING id INTO v_aviso;
    INSERT INTO fila.aviso_personal (tipo, telefono, aviso_micro_id, recorrido)
    SELECT 'micro', tp.telefono, v_aviso, v.nombre
      FROM consulta.telefono_personal tp
     WHERE tp.recorrido_id = p_recorrido_id AND tp.activo;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    UPDATE fila.aviso_micro SET destinatarios = v_n WHERE id = v_aviso;
    INSERT INTO fila.evento (tipo, actor, detalle)
    VALUES ('aviso_micro', left(p_guardia, 100),
            jsonb_build_object('recorrido', v.nombre, 'sede', p_sede, 'destinatarios', v_n));
    RETURN QUERY SELECT v_aviso, v.nombre, v_n;
END $$;

REVOKE ALL ON fila.micro_bodega FROM PUBLIC;
REVOKE ALL ON FUNCTION fila.micro_activo(text), fila.configurar_micro_bodega(text, boolean, text) FROM PUBLIC;
GRANT SELECT ON fila.micro_bodega TO gestion_tablero;
GRANT EXECUTE ON FUNCTION fila.configurar_micro_bodega(text, boolean, text) TO gestion_tablero;
GRANT EXECUTE ON FUNCTION fila.micro_activo(text) TO gestion_tablero, fila_guardia;

COMMIT;
