-- DMZ: leer la patente con la cámara de la tablet del portón (botón «Leer patente»).
--
-- El guardia saca la foto de la patente; la fila la manda a leer a DeepSeek (la misma clave que
-- ya usa la Suite para certificados y CV, SJ_IA_DEEPSEEK_API_KEY en /etc/suite/fila.env) y la
-- compara con los camiones de hoy de la bodega. La consola propone el camión y el guardia
-- siempre confirma. La foto no se guarda; en fila.evento queda la lectura en texto
-- (tipo 'lectura_patente') para saber qué se mandó afuera.
--
-- Parámetros por bodega (Gestión → Parámetros → Fila de uva → Lectura de patente). Sin fila
-- valen los de por defecto: prendido, 70 % de confianza mínima para proponer y 3 candidatos.
--
-- Sólo la DMZ: Suite no cambia. Se aplica con el rol administrador ANTES de instalar la
-- versión nueva (el código anterior sigue andando con esto aplicado, y el nuevo sin esto usa
-- los valores por defecto). Transaccional e idempotente.

BEGIN;

CREATE TABLE IF NOT EXISTS fila.parametro_lector_patente (
    sede text PRIMARY KEY CHECK (sede ~ '^[a-z0-9_-]{2,30}$'),
    activo boolean NOT NULL DEFAULT true,
    -- Qué tan segura tiene que ser la lectura (parecido × confianza del lector) para proponer un
    -- camión. Con menos, la consola muestra las opciones y el guardia elige.
    confianza_minima integer NOT NULL DEFAULT 70 CHECK (confianza_minima BETWEEN 0 AND 100),
    -- Cuántos camiones parecidos se muestran como máximo.
    candidatos integer NOT NULL DEFAULT 3 CHECK (candidatos BETWEEN 1 AND 10),
    actualizado_por text NOT NULL,
    actualizado_en timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION fila.fijar_parametro_lector_patente(
    p_sede text, p_activo boolean, p_confianza integer, p_candidatos integer, p_actor text
) RETURNS fila.parametro_lector_patente
LANGUAGE plpgsql SECURITY DEFINER SET search_path = fila, pg_temp AS $$
DECLARE v fila.parametro_lector_patente;
BEGIN
    IF p_actor IS NULL OR btrim(p_actor) = '' THEN
        RAISE EXCEPTION 'falta quién hace el cambio' USING ERRCODE = 'P0001';
    END IF;
    IF p_sede IS NULL OR p_sede !~ '^[a-z0-9_-]{2,30}$' THEN
        RAISE EXCEPTION 'sede inválida' USING ERRCODE = 'P0001';
    END IF;
    IF p_activo IS NULL THEN
        RAISE EXCEPTION 'falta si la lectura de patentes está prendida' USING ERRCODE = 'P0001';
    END IF;
    IF p_confianza IS NULL OR p_confianza NOT BETWEEN 0 AND 100 THEN
        RAISE EXCEPTION 'la confianza mínima tiene que ir de 0 a 100' USING ERRCODE = 'P0001';
    END IF;
    IF p_candidatos IS NULL OR p_candidatos NOT BETWEEN 1 AND 10 THEN
        RAISE EXCEPTION 'los camiones a mostrar tienen que ir de 1 a 10' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO fila.parametro_lector_patente AS p
        (sede, activo, confianza_minima, candidatos, actualizado_por, actualizado_en)
    VALUES (p_sede, p_activo, p_confianza, p_candidatos, left(btrim(p_actor), 100), now())
    ON CONFLICT (sede) DO UPDATE SET activo = EXCLUDED.activo,
        confianza_minima = EXCLUDED.confianza_minima, candidatos = EXCLUDED.candidatos,
        actualizado_por = EXCLUDED.actualizado_por, actualizado_en = now()
    RETURNING * INTO v;
    INSERT INTO fila.evento (tipo, actor, detalle)
    VALUES ('parametro_lector_patente', v.actualizado_por, to_jsonb(v));
    RETURN v;
END $$;

-- ==========================================================================================
-- Permisos
-- ==========================================================================================

REVOKE ALL ON fila.parametro_lector_patente FROM PUBLIC;
REVOKE ALL ON FUNCTION fila.fijar_parametro_lector_patente(text, boolean, integer, integer, text)
    FROM PUBLIC;

-- Consola de la guardia: lee los parámetros de su bodega. Para comparar usa lo que ya puede leer
-- (fila.viaje, fila.turno, fila.vehiculo, fila.productor) y anota la lectura en fila.evento.
GRANT SELECT ON fila.parametro_lector_patente TO fila_guardia;

-- Gestión (rol gestion_tablero): ve los parámetros y los cambia sólo con la función.
GRANT SELECT ON fila.parametro_lector_patente TO gestion_tablero;
GRANT EXECUTE ON FUNCTION fila.fijar_parametro_lector_patente(text, boolean, integer, integer, text)
    TO gestion_tablero;

COMMIT;
