-- DMZ: la segunda empresa es JUVIAR (con V). Hasta ahora se guardaba como 'JUBIAR'.
--
-- Corrige el código guardado y deja la base aceptando sólo el correcto:
--   * consulta.telefono_personal.empresa (celulares del personal, infra/034): filas y CHECK;
--   * consulta.personal_evento (historial de esos celulares): el campo empresa de antes/después;
--   * fila.mensaje_rrhh.empresa (mensajes del personal para RRHH, infra/042).
--
-- El CHECK queda sólo con 'ENAV' y 'JUVIAR': las filas se corrigen en la misma transacción, así
-- que no hace falta aceptar las dos. Para no depender del orden de instalación, un disparador
-- convierte 'JUBIAR' en 'JUVIAR' al guardar: si Gestión todavía tiene la versión anterior y da de
-- alta a alguien de Juviar, se guarda bien en lugar de rechazarse.
--
-- Se aplica en la DMZ con el rol administrador, antes o después de instalar Gestión.
-- Transaccional e idempotente: se puede volver a correr.

BEGIN;

-- El CHECK de infra/034 no tiene nombre propio: se busca por su definición.
DO $$
DECLARE
    v_nombre text;
BEGIN
    FOR v_nombre IN
        SELECT c.conname FROM pg_constraint c
         WHERE c.conrelid = 'consulta.telefono_personal'::regclass AND c.contype = 'c'
           AND pg_get_constraintdef(c.oid) LIKE '%empresa%'
    LOOP
        EXECUTE format('ALTER TABLE consulta.telefono_personal DROP CONSTRAINT %I', v_nombre);
    END LOOP;
END $$;

CREATE OR REPLACE FUNCTION consulta.empresa_con_v() RETURNS trigger
LANGUAGE plpgsql SET search_path = consulta, pg_temp AS $$
BEGIN
    IF upper(btrim(NEW.empresa)) = 'JUBIAR' THEN
        NEW.empresa := 'JUVIAR';
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION consulta.empresa_con_v() FROM PUBLIC;

DROP TRIGGER IF EXISTS tg_personal_empresa_con_v ON consulta.telefono_personal;
CREATE TRIGGER tg_personal_empresa_con_v BEFORE INSERT OR UPDATE OF empresa ON consulta.telefono_personal
    FOR EACH ROW EXECUTE FUNCTION consulta.empresa_con_v();

-- Sólo cambia el código: no toca quién ni cuándo se actualizó la fila.
UPDATE consulta.telefono_personal SET empresa = 'JUVIAR' WHERE empresa = 'JUBIAR';

ALTER TABLE consulta.telefono_personal
    ADD CONSTRAINT telefono_personal_empresa_check CHECK (empresa IN ('ENAV', 'JUVIAR'));

UPDATE consulta.personal_evento
   SET antes = jsonb_set(antes, '{empresa}', '"JUVIAR"')
 WHERE antes ->> 'empresa' = 'JUBIAR';
UPDATE consulta.personal_evento
   SET despues = jsonb_set(despues, '{empresa}', '"JUVIAR"')
 WHERE despues ->> 'empresa' = 'JUBIAR';

DO $$
BEGIN
    IF to_regclass('fila.mensaje_rrhh') IS NOT NULL THEN
        UPDATE fila.mensaje_rrhh SET empresa = 'JUVIAR' WHERE empresa = 'JUBIAR';
    END IF;
END $$;

COMMIT;
