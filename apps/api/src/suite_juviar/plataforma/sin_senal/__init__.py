"""Formularios de celular que se cargan sin señal (finca, planta) y se envían al volver.

El celular guarda lo cargado en una cola local y lo manda en orden cuando hay señal. Cada envío
lleva un identificador único (cabecera ``X-Envio-Id``) y la hora real en que se cargó
(``X-Envio-Momento``): si un reintento llega dos veces, el servidor devuelve la respuesta de la
primera vez sin volver a registrarlo. Se guardan las dos horas: la de carga y la de recepción.
"""
