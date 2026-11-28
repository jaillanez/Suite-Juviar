"""Plan de mantenimiento de ejemplo para una bodega: sólo se carga con el botón, nunca solo.

Cada grupo se aplica a los tipos de equipo cuyo nombre contiene alguna de sus palabras
(sin importar mayúsculas ni acentos). Un tipo toma el primer grupo que coincide.
"""

from __future__ import annotations

import unicodedata

from ..domain.preventivo import Frecuencia

# (nombre, frecuencia, cada, pasos)
Tarea = tuple[str, Frecuencia, int | None, tuple[str, ...]]
D, H, V = Frecuencia.DIAS, Frecuencia.HORAS, Frecuencia.VENDIMIA

PLAN_EJEMPLO: tuple[tuple[tuple[str, ...], tuple[Tarea, ...]], ...] = (
    (("autoelevador", "montacarga", "clark", "zampi", "apilador"), (
        ("Control semanal del autoelevador", D, 7, (
            "Probar frenos, freno de mano y bocina",
            "Revisar luces y alarma de retroceso",
            "Controlar nivel de aceite del motor, del hidráulico y del agua",
            "Revisar cubiertas y llantas",
            "Revisar cadenas de la torre y pérdidas en los cilindros",
            "Si es eléctrico: controlar la carga y el agua de la batería",
        )),
        ("Service de motor", H, 250, (
            "Cambiar aceite y filtro de aceite",
            "Limpiar o cambiar filtro de aire",
            "Engrase general",
        )),
        ("Revisión completa antes de vendimia", V, None, (
            "Revisar desgaste de cadenas, rodillos y uñas",
            "Revisar mangueras y cilindros del hidráulico",
            "Revisar frenos a fondo",
            "Probar el cinturón de seguridad y el techo protector",
        )),
    )),
    (("compresor",), (
        ("Purga y control semanal", D, 7, (
            "Purgar el agua del tanque",
            "Controlar el nivel de aceite",
            "Revisar pérdidas de aire en mangueras y uniones",
        )),
        ("Limpieza del filtro de aire", D, 30, (
            "Sacar y soplar el filtro de aire",
            "Cambiarlo si está roto o muy sucio",
        )),
        ("Cambio de aceite y filtros", H, 2000, (
            "Cambiar el aceite",
            "Cambiar filtro de aceite y separador",
            "Revisar correas",
        )),
        ("Prueba de válvula de seguridad antes de vendimia", V, None, (
            "Probar que la válvula de seguridad abra",
            "Controlar el manómetro y el presostato",
        )),
    )),
    (("frio", "enfriador", "refrigera", "chiller", "frigorif", "intercambiador"), (
        ("Control semanal del equipo de frío", D, 7, (
            "Anotar presiones de alta y de baja",
            "Controlar la temperatura de salida",
            "Escuchar ruidos raros en el compresor",
            "Revisar pérdidas de agua o de glicol",
        )),
        ("Limpieza de condensadores", D, 30, (
            "Cortar la tensión",
            "Limpiar con agua o aire el condensador",
            "Revisar que los ventiladores giren bien",
        )),
        ("Puesta a punto antes de vendimia", V, None, (
            "Control de gas refrigerante y pérdidas (lo hace un técnico matriculado)",
            "Controlar nivel y concentración del glicol o alcohol",
            "Controlar aceite del compresor",
            "Revisar contactores y tablero",
            "Revisar las bombas de circulación",
        )),
    )),
    (("moledora", "despalilladora", "molino", "estrujadora", "molienda"), (
        ("Limpieza y control después de la jornada", D, 1, (
            "Lavar con agua a presión",
            "Sacar escobajos y restos trabados",
            "Mirar rodillos y paletas",
        )),
        ("Engrase semanal", D, 7, (
            "Engrasar rodamientos",
            "Revisar y tensar correas y cadenas",
        )),
        ("Puesta a punto antes de vendimia", V, None, (
            "Revisar rodillos y su separación",
            "Cambiar paletas gastadas",
            "Revisar el cilindro perforado (zaranda)",
            "Controlar nivel de aceite del reductor",
            "Probar protecciones y parada de emergencia",
        )),
    )),
    (("prensa",), (
        ("Limpieza de la prensa", D, 7, (
            "Lavar membrana o platos y canales de escurrido",
            "Revisar que no queden orujos en los drenajes",
        )),
        ("Control del hidráulico o neumático", D, 30, (
            "Controlar el nivel de aceite hidráulico",
            "Revisar mangueras y pérdidas",
            "Probar presostatos y manómetros",
        )),
        ("Puesta a punto antes de vendimia", V, None, (
            "Cambiar filtros del hidráulico",
            "Revisar la membrana (prensa neumática)",
            "Revisar telas y canales de drenaje",
            "Probar las seguridades de puertas y parada de emergencia",
        )),
    )),
    (("tablero", "electric"), (
        ("Inspección mensual del tablero", D, 30, (
            "Revisar térmicas y disyuntores",
            "Probar el disyuntor diferencial con el botón de prueba",
            "Mirar que no haya cables recalentados ni olor a quemado",
            "Puerta cerrada y cartel de riesgo eléctrico en su lugar",
        )),
        ("Ajuste de conexiones antes de vendimia", V, None, (
            "Cortar la tensión y bloquear",
            "Ajustar borneras y conexiones",
            "Limpiar el polvo",
            "Medir la puesta a tierra",
        )),
    )),
    (("caldera", "vapor"), (
        ("Control semanal de la caldera", D, 7, (
            "Purgar la caldera",
            "Controlar nivel de agua y presión",
            "Probar la válvula de seguridad",
        )),
        ("Revisión antes de vendimia", V, None, (
            "Limpieza de hogar y tubos",
            "Revisión del quemador",
            "Control de presostatos y válvulas",
        )),
    )),
    (("generador", "electrogeno", "grupo"), (
        ("Prueba en marcha mensual", D, 30, (
            "Arrancar y dejar andando 15 minutos",
            "Controlar aceite, agua y combustible",
            "Revisar batería y bornes",
        )),
        ("Service del motor", H, 250, (
            "Cambiar aceite y filtros",
            "Revisar correas y mangueras",
        )),
    )),
    (("filtro", "tangencial", "centrifuga de vino"), (
        ("Limpieza después de usar", D, 7, (
            "Lavar placas, cartuchos o membranas según el equipo",
            "Revisar juntas y pérdidas",
        )),
        ("Revisión antes de vendimia", V, None, (
            "Cambiar juntas gastadas",
            "Revisar la bomba del filtro",
            "Controlar manómetros",
        )),
    )),
    (("llenadora", "embotell", "taponadora", "etiquetadora", "encapsuladora", "linea"), (
        ("Limpieza y engrase semanal", D, 7, (
            "Limpiar picos y partes en contacto con el vino",
            "Engrasar guías y cadenas",
            "Revisar sensores y protecciones",
        )),
        ("Revisión general anual", D, 365, (
            "Cambiar juntas y gomas gastadas",
            "Revisar reductores y nivel de aceite",
            "Calibrar el nivel de llenado",
        )),
    )),
    (("cinta", "sinfin", "tornillo", "tolva", "transportador", "noria"), (
        ("Engrase semanal", D, 7, (
            "Engrasar rodamientos",
            "Revisar y tensar cadenas o cintas",
            "Limpiar restos de orujo y escobajo",
        )),
        ("Puesta a punto antes de vendimia", V, None, (
            "Revisar el desgaste del sinfín o de la cinta",
            "Controlar el reductor y su aceite",
            "Probar la parada de emergencia",
        )),
    )),
    (("bomba",), (
        ("Revisión semanal de la bomba", D, 7, (
            "Revisar pérdidas en el sello mecánico o la empaquetadura",
            "Escuchar ruidos y vibraciones raras",
            "Tocar el motor y los rodamientos: que no estén muy calientes",
            "Revisar mangueras, abrazaderas y uniones",
            "Limpiar el filtro de entrada",
        )),
        ("Engrase de rodamientos", D, 90, (
            "Engrasar rodamientos del motor y de la bomba",
            "Revisar el acople y la alineación",
        )),
        ("Puesta a punto antes de vendimia", V, None, (
            "Cambiar sello mecánico o empaquetadura si está gastado",
            "Revisar impulsor (centrífuga) o pistones y válvulas (de pistón)",
            "Revisar el variador, la botonera y el cable",
            "Probar con agua antes de usarla con mosto",
        )),
    )),
    (("motor", "reductor"), (
        ("Engrase mensual", D, 30, (
            "Engrasar rodamientos",
            "Revisar ruidos, vibraciones y temperatura",
        )),
        ("Control de aceite del reductor", D, 90, (
            "Controlar el nivel de aceite",
            "Revisar pérdidas por retenes",
        )),
    )),
    (("tanque", "vasija", "pileta", "deposito"), (
        ("Revisión antes de vendimia", V, None, (
            "Revisar válvulas, canillas y juntas",
            "Revisar la camisa de frío y sus conexiones",
            "Probar la válvula de presión y vacío",
            "Revisar escaleras y barandas",
        )),
    )),
)


def normalizar(texto: str) -> str:
    sin_acentos = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in sin_acentos if not unicodedata.combining(c)).casefold()


def tareas_de_ejemplo(nombre_tipo: str) -> tuple[Tarea, ...]:
    nombre = normalizar(nombre_tipo)
    for palabras, tareas in PLAN_EJEMPLO:
        if any(p in nombre for p in palabras):
            return tareas
    return ()
