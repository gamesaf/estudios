# Perfiles verificados

El código queda desactivado sin `ESTUDIOS_ACTIVAR_PERFILES`. No contiene
la entrada de la demo por nombre ni sus credenciales. Configura primero
Google OIDC y el respaldo de PostgreSQL en el entorno de pruebas. Para
activar, utiliza la configuración privada del servidor, no el repositorio:

```toml
ESTUDIOS_ACTIVAR_PERFILES = "1"
DB_URL = "<DSN PostgreSQL privado, propietario de las tablas>"
[auth]
redirect_uri = "https://<dominio-de-la-app>/oauth2callback"
cookie_secret = "<secreto aleatorio exclusivo>"
[auth.google]
client_id = "<cliente OAuth web de Google>"
client_secret = "<secreto del cliente de Google>"
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"
```

El cliente OAuth de escritorio usado en la demo no sirve como cliente web.
Registra la redirección exacta en Google antes de activar. Prueba con dos
cuentas. La primera conexión autorizada protege las tablas contra el acceso
de la API pública de Supabase. Revisa antes si otra integración depende de
ese acceso. Los exámenes anteriores, sin propietario, se conservan pero no
aparecen para ningún perfil nuevo. No se realiza un borrado automático.

Una vez migrada esa base, no restaures el acceso antiguo sin evaluar los
datos: la aplicación anterior no filtraba por propietario.

Los avisos son opcionales. En el entorno privado configura
`ESTUDIOS_AVISOS_ENABLED=1`, `ESTUDIOS_AVISOS_DESTINO` y el remitente autorizado
con `ESTUDIOS_GMAIL_REMITENTE` y `ESTUDIOS_GMAIL_CREDENCIALES` para Gmail API.
La autorización del portátil no se copia al servidor. Verifica una entrega
de extremo a extremo antes de depender de los avisos. Nunca subas correos
de configuración, archivos de credenciales, tokens ni bases de datos.
