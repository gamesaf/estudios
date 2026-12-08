"""Aviso mínimo de registro. Desactivado hasta configurar un remitente SMTP."""
from contextlib import contextmanager
from email.message import EmailMessage
import json
import logging
import os
import smtplib
import ssl

def destino_configurado() -> str:
    return os.environ.get("ESTUDIOS_AVISOS_DESTINO", "").strip()
ASUNTO = "Nueva cuenta en Estudio Inteligente"
CUERPO = "Se ha creado una nueva cuenta en Estudio Inteligente."
log = logging.getLogger(__name__)


@contextmanager
def conexion_cifrada(host: str, puerto: int, timeout: int):
    contexto = ssl.create_default_context()
    if puerto == 587:
        with smtplib.SMTP(host, puerto, timeout=timeout) as cliente:
            cliente.ehlo()
            cliente.starttls(context=contexto)
            cliente.ehlo()
            yield cliente
    else:
        with smtplib.SMTP_SSL(host, puerto, timeout=timeout, context=contexto) as cliente:
            yield cliente


def _mensaje_alta(remitente: str, nombre: str, correo: str) -> EmailMessage:
    mensaje = EmailMessage()
    mensaje["From"] = remitente
    mensaje["To"] = destino_configurado()
    mensaje["Subject"] = ASUNTO
    nombre = " ".join(nombre.split())
    correo = " ".join(correo.split())
    mensaje.set_content(f"{CUERPO}\n\nNombre: {nombre}\nCorreo: {correo}")
    return mensaje


def _notificar_por_gmail(datos: str, nombre: str, correo: str) -> bool:
    from perfiles_verificados.acceso_gmail import SCOPES, comprobar_cuenta, enviar, remitente_configurado

    try:
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import AuthorizedSession
        cuenta = Credentials.from_authorized_user_info(json.loads(datos), scopes=SCOPES)
        mensaje = _mensaje_alta(remitente_configurado(), nombre, correo)
        with AuthorizedSession(cuenta) as sesion:
            if not comprobar_cuenta(sesion):
                log.warning("Aviso no enviado: la cuenta autorizada no coincide con el remitente configurado.")
                return False
            enviar(sesion, mensaje)
    except Exception as error:
        log.warning("Aviso no enviado mediante Gmail (%s).", type(error).__name__)
        return False
    return True


def notificar_alta(nombre: str, correo: str) -> bool:
    if os.environ.get("ESTUDIOS_AVISOS_ENABLED") != "1":
        return False
    if not destino_configurado():
        log.warning("Aviso no enviado: falta configurar el destinatario.")
        return False
    datos_gmail = os.environ.get("ESTUDIOS_GMAIL_CREDENCIALES")
    if datos_gmail:
        return _notificar_por_gmail(datos_gmail, nombre, correo)
    host = os.environ.get("ESTUDIOS_SMTP_HOST", "").strip()
    remitente = os.environ.get("ESTUDIOS_SMTP_USER", "").strip()
    password = os.environ.get("ESTUDIOS_SMTP_PASSWORD")
    if not all((host, remitente, password)):
        log.warning("Aviso de alta no enviado: falta configurar el remitente SMTP.")
        return False
    try:
        puerto = int(os.environ.get("ESTUDIOS_SMTP_PORT", "465"))
        mensaje = _mensaje_alta(remitente, nombre, correo)
        with conexion_cifrada(host, puerto, timeout=8) as cliente:
            cliente.login(remitente, password)
            cliente.send_message(mensaje)
    except (OSError, ValueError):
        # No mostrar secretos ni bloquear la cuenta si falla el correo.
        log.warning("Aviso de alta no enviado: el servidor de correo rechazó la operación o no respondió.")
        return False
    return True
