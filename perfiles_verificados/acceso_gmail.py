"""Permiso de envío para una única cuenta local, sin acceso de lectura a Gmail."""
import base64
import os

def remitente_configurado() -> str:
    return os.environ.get("ESTUDIOS_GMAIL_REMITENTE", "").strip().lower()
SCOPES = (
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/gmail.send",
)
USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
GMAIL_SEND = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"


def comprobar_cuenta(sesion):
    r = sesion.get(USERINFO, timeout=10)
    r.raise_for_status()
    usuario = r.json()
    return usuario.get("email_verified") is True and usuario.get("email", "").lower() == remitente_configurado() and bool(remitente_configurado())


def enviar(sesion, mensaje):
    r = sesion.post(GMAIL_SEND, timeout=12, json={
        "raw": base64.urlsafe_b64encode(mensaje.as_bytes()).decode("ascii"),
    })
    r.raise_for_status()
    if not r.json().get("id"):
        raise ValueError("Gmail no devolvió un identificador de mensaje.")
