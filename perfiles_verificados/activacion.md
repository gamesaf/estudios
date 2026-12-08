# Acceso con nombre de usuario y contraseña

La entrada en la raíz (`app.py`) utiliza el acceso privado por defecto.
Mantén el valor existente de `DB_URL` en la configuración privada de Streamlit.
El rol de PostgreSQL del servidor debe ser el propietario de las tablas de la app.

No se necesita Google, Gmail, un correo ni claves OAuth para iniciar sesión.
Las cuentas se identifican con un nombre único, sin distinguir mayúsculas,
y cada contraseña se verifica con Argon2id y una sal aleatoria. No se guarda
ni se registra la contraseña original. El formulario limita los intentos.
No hay recuperación de contraseña por correo.

La migración se ejecuta en una transacción. No borra exámenes antiguos:
como no tienen dueño, no aparecen en los perfiles nuevos. La base mantiene
sus controles por fila y restringe el acceso directo desde las APIs públicas.
No se debe desplegar la versión antigua, que consultaba datos sin propietario,
sobre la misma base una vez migrada.

Si quedan secciones de Google `[auth]` o `[auth.google]` en los secretos
de Streamlit, ya no se usan para la entrada y pueden retirarse sin tocar
`DB_URL` u otros secretos existentes. No publiques los secretos ni la base.
