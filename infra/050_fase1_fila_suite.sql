-- SUITE: el publicador de contactos trae lo que el productor hizo por el bot (infra/050 DMZ).
--
-- «Mis contactos» del bot deja en la DMZ (consulta.contacto_bot) las invitaciones aceptadas,
-- rechazadas o vencidas y los celulares quitados. El publicador de contactos
-- (suite_juviar.workers.contactos_worker) los lleva a terceros.contacto_whatsapp, deja el
-- historial (terceros.contacto_evento y terceros.invitacion_contacto) y los vuelve a publicar.
-- Así Gestión sigue siendo la dueña de los contactos y ve lo que se hizo por WhatsApp.
--
-- Sólo permisos: las tablas y los valores ('invitacion', 'invitado', 'validado', 'baja',
-- 'invitacion_anulada') existen desde infra/018 y 036.
-- Se aplica en la base de Suite antes de instalar la versión nueva. Idempotente.

BEGIN;

GRANT USAGE ON SCHEMA terceros TO contactos_publicador_suite;
GRANT SELECT, INSERT, UPDATE ON terceros.contacto_whatsapp TO contactos_publicador_suite;
GRANT SELECT, INSERT ON terceros.contacto_evento, terceros.invitacion_contacto TO contactos_publicador_suite;
GRANT USAGE ON SEQUENCE terceros.contacto_evento_id_seq, terceros.invitacion_contacto_id_seq
    TO contactos_publicador_suite;
-- encolar() vuelve a publicar el contacto: INSERT … ON CONFLICT DO UPDATE.
GRANT SELECT, INSERT, UPDATE ON terceros.contacto_publicacion TO contactos_publicador_suite;

COMMIT;
