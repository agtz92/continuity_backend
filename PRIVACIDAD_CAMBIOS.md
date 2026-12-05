# Privacidad y manejo de datos: bitácora

Registro vivo del trabajo para que el manejo de datos coincida con la política de
privacidad. Cubre backend, web (`frontend/`) y móvil (`continuity-mobile/`).
Se actualiza cada vez que se cierra o se agrega algo.

- **Proyecto en continuu.it:** "Privacidad y manejo de datos" (`3b439d48-5577-48da-9a65-7ad41aceeb0a`).
- **Última actualización:** 2026-12-05 (política pública con claves de API y Meta Muse; permiso en la app)

---

## Hecho

### 2026-12-05: política pública y permiso en la app para Meta Muse
- Política (`landing.privacy`, en/es, fecha 5 de diciembre de 2026): "Conexión con clientes de IA" explica las claves de API (lectura; lectura y cambios en Studio; nunca borrar; caducan; se revocan), que lo que Muse lee llega a Meta bajo su política y puede usarse para entrenar, y qué guardamos (hash, nombre, fechas). "Con quién compartimos" aclara que los clientes de IA conectados no son proveedores nuestros. Derechos y conservación mencionan las claves.
- Móvil (v2): alerta de permiso explícito antes de crear una clave (App Review 5.1.2(i)). La web no la tiene.
- App Store: las etiquetas de App Privacy no cambian; notas para el revisor en `docs/aso/app-store-v2-privacidad.md`.
- [ ] Avisar en el producto o por correo del cambio de política, como promete la sección "Cambios en esta política", si se considera significativo.

### 2026-12-04: claves de escritura del conector MCP (Studio)
- Las claves `cty_…` ahora tienen alcance `read` (por defecto) o `write`. `write` solo se crea con plan Studio/Admin y caduca a 30/90/365 días, como las de lectura (nunca "sin caducidad"). El plan se revisa en cada petición: si baja, la clave se comporta como el plan nuevo.
- Con `write` Muse puede crear y editar, pero **no borrar** (`delete_*`) ni matar o archivar proyectos: aún no hay papelera para deshacerlo.
- Límite propio para cambios con clave (`MCP_KEY_WRITE_RATE`, 60/h). Cada cambio queda en el log del servidor (`mcp.key_write`, usuario, id de clave y tool) y en la bitácora del usuario por los eventos de cada servicio.
- [ ] Bitácora por clave visible para el usuario (hoy solo en logs del servidor).

### 2026-12-04: claves de solo lectura del conector MCP (Meta Muse) (sin commit)
- Modelo `McpPersonalToken` (`core/0044`, con RLS): claves `cty_…` que el usuario crea en Ajustes → Plugins → Meta Muse para conectores que solo aceptan API key (conectores custom de Muse, scripts). Se guarda **solo el hash** sha256; la clave se muestra una vez. Caducan a 30/90/365 días, máximo 10 activas, se revocan al instante.
- Siempre de **solo lectura**: `/mcp/` no anuncia ni ejecuta tools que modifican datos con estas claves, sin importar el plan. Scoping por `user_id` igual que OAuth.
- Altas y revocaciones quedan en `OAuthConnectionEvent` (`client_id = pat:<id>`). Se borran con la cuenta (`USER_OWNED_MODELS`) y no van en la exportación (credencial).
- La página avisa que lo que lea Muse queda sujeto a la política de Meta, que puede usarlo para entrenar sus modelos salvo que el usuario lo apague en Muse.
- [x] La política de privacidad pública no menciona a Meta Muse como destino posible de los datos cuando el usuario conecta una clave. (Hecho 2026-12-05.)
- [ ] `ai_consent` no cubre el conector (ni Claude ni Muse): la inferencia es del lado del cliente que el usuario eligió. Decidir si debe mencionarse.

### 2026-12-02: página pública para eliminar la cuenta (requisito de Google Play)
- `continuu.it/delete-account` y `/es/delete-account` (`LegalPage` kind `deleteAccount`, textos en `landing.deleteAccount`, en el sitemap). Se abre sin iniciar sesión: Play pide una URL pública para la ficha.
- Explica los tres caminos (app, web, correo), qué se borra y qué se conserva, alineado con "Conservación de los datos" de la política. Soporte enlaza a la página.
- Compromiso nuevo: las solicitudes por correo a hello@continuu.it se verifican y se ejecutan **en 7 días**. Hoy es manual (no hay herramienta de admin para borrar una cuenta ajena).
- [ ] Funcionalidad de admin para borrar la cuenta de otra persona (manage.py o panel de admin). Tarea en el proyecto "Continuuit PlayStore" de continuu.it.

### 2026-12-02: permiso explícito para mandar datos a Anthropic (App Review 5.1.2(i))
- `NotificationSettings.ai_consent` + `ai_consent_at` (migración `notifications/0020`); van en la exportación de datos. `None` = nunca se preguntó, `False` = retirado.
- Móvil: Loop (Studio) pregunta antes de mostrar el chat; al cerrar un proyecto hay un interruptor apagado para la reflexión; se retira en Más › Perfil.
- Servidor: retirado bloquea chat, captura con IA y reflexión en todos los canales. Desde el móvil la reflexión exige un sí (`core/assistant/consent.py`).
- La reflexión y el patrón del cementerio se guardan en español e inglés (`core/0043`): la traducción es una llamada más a Anthropic con el mismo texto.
- [ ] La web no pregunta: se apoya en la política. Decidir si también debe pedirlo.
- [ ] Apps anteriores al build 8 no preguntan en el chat (no tienen la pantalla).

### 2026-11-19: Google Analytics en gsd.continuu.it, con consentimiento propio (sin commit, repo `vice-city`)
- El juego GSD: ContinuuCity carga GA (`src/analytics.js`, misma propiedad `G-9QLNMQSL0N`) **solo después de "Aceptar"** en un aviso propio. El consentimiento de www vive en su localStorage y no se puede leer desde el subdominio, así que el juego pregunta por separado (`gsd:analytics-consent`).
- Consent Mode igual que la web: analítica `granted`, todo lo de anuncios `denied`. "Rechazar" borra `_ga`/`_ga_*`/`_gid` (también en `.continuu.it`) y recarga si ya estaba midiendo. "Cookies" en la ayuda vuelve a preguntar.
- Solo se manda `origin + pathname` como `page_location`: la URL puede traer el `?code=` del OAuth. Con `?connect` (viene del dashboard y se va al OAuth) no se carga nada.
- [ ] La política de privacidad no menciona el subdominio del juego.
- [ ] En móvil el enlace "Cookies" no se ve (`#help` está oculto bajo 700 px); el aviso inicial sí aparece.

### 2026-11-17: sweep de permisos de admin reforzado + campos privilegiados (sin commit)
- `core/admin_api/tests/test_permission_sweep.py` reescrito. El viejo llamaba cada mutation sin argumentos, así que casi todas morían en la validación de GraphQL antes de llegar a `_admin_user_id` y el test pasaba aunque faltara el chequeo (probado: quitando el chequeo de `core/feedback/schema.py`, el viejo pasaba y el nuevo falla).
- Ahora arma argumentos válidos desde el schema para **todas** las queries y mutations `admin*` (64) y exige `FORBIDDEN` para no-admin y `UNAUTHENTICATED`/`FORBIDDEN` para anónimo. Un control confirma que un admin sí pasa.
- Nuevo: ningún campo de usuario acepta `isAdmin`, `role`, `plan`, `userId`, `isBillingExempt`, `betaCohort` ni campos de billing (lista `PRIVILEGED_FIELDS`). Mandar `isAdmin`/`plan` extra a `updateNotificationSettings`, `updateProfile` o `completeOnboarding` se rechaza y la cuenta sigue normal. Un perfil nuevo nunca nace admin.
- Auditoría: no hay asignación masiva. Las mutations y vistas REST leen campo por campo, y `restoreBackup` usa la lista blanca `FIELDS` y fuerza el `user_id` del servidor. `is_admin` solo lo escriben `adminSetUserIsAdmin` y `manage.py promote_admin`.
- [x] Sesión de `applereview@continuu.it` revocada (sus tokens se pegaron en una conversación el 2026-11-17).
- [x] `NotificationSettings.is_admin` (duplicado de `AccountProfile.is_admin`, nunca usado para permisos) salió del modelo, del admin de Django, del export y de las consultas de web y móvil. Fase 1, migración `notifications/0018`: la columna se queda con `db_default=false` para que la instancia vieja de Render no truene durante el deploy. Los campos GraphQL `NotificationSettings.isAdmin` y `NotificationPrefs.isAdmin` siguen (deprecados) para builds viejas de la app, pero ahora reflejan `AccountProfile.is_admin`.
- [x] Fase 2 (`notifications/0019`): se borra la columna `is_admin` de `notifications_notificationsettings`.
- [x] MFA (TOTP) obligatorio para el panel de admin (sin commit). `core/auth.py` pasa el claim `aal` del JWT al contexto y `_admin_user_id` exige `aal2` a los admins (código `MFA_REQUIRED`; un no-admin sigue recibiendo `FORBIDDEN`). La web (`AdminMfaGate`) registra el factor con QR o pide el código. Interruptor de emergencia: `ADMIN_REQUIRE_MFA=false` en Render. Detalle en `docs/admin-panel.md`.
- [x] El sitio Django `/admin/` (login de solo contraseña) queda apagado en producción: `DJANGO_ADMIN_ENABLED`, por defecto igual a `DEBUG`. Al apagarlo no había ninguna cuenta staff ni superusuario. Test: `core/tests/test_django_admin_site.py`.
- [ ] El canal Realtime `admin` (solo señales `{table, op}`, sin datos) no exige `aal2`.

### 2026-11-06: la web borra la caché de Apollo al cerrar sesión
- `frontend/src/app/providers.tsx`: con `SIGNED_OUT` ahora también corre `apolloClient.clearStore()`. Antes solo se vaciaba la cola de captura, y si otra cuenta entraba en la misma pestaña podía ver por un momento los datos en memoria de la anterior.
- El móvil ya lo hacía (`clearUserData` en `continuity-mobile/src/lib/signOut.ts`), y ahora también olvida el `/usage` compartido.

### 2026-11-05: auditoría de aislamiento entre usuarios + RLS deny-all explícito (sin commit, sin desplegar)
- Auditoría de cada punto de entrada que devuelve o cambia datos del usuario: GraphQL, REST del asistente, MCP, OAuth, ICS y unsubscribe. Todos filtran por `user_id` excepto uno:
  - **Arreglado:** `promoteIdea(categoryId)` aceptaba la categoría de otra cuenta. Con eso, B veía el nombre y el color de la categoría de A en su `analytics`. Ahora el id ajeno se descarta (`core/services/ideas.py`).
- RLS: las 51 tablas de `public` ya tenían RLS sin políticas, que equivale a negar todo a `anon` y `authenticated`. Lo hicimos explícito y a prueba de errores (`core/rls.py`, migración `0040`):
  - una política RESTRICTIVE `using (false)` en cada tabla;
  - se revocan los privilegios de esos dos roles;
  - el post_migrate cubre las tablas nuevas.
  - **No** se escribieron políticas "dueño lee sus filas": ningún cliente lee tablas directo y la anon key es pública. Verificar en producción con `python manage.py check_rls`.
- Tests: `core/tests/test_cross_user_isolation.py`, `core/assistant/tests/test_cross_user.py` y `core/tests/test_rls_posture.py` (este último solo en Postgres de Supabase).
- **Arreglado (mismo día):** el callback de Google OAuth (Tasks/Calendar) guardaba el token de Google bajo el `uid` del `state`, sin saber quién estaba en el navegador. B podía mandarle a A su enlace de consentimiento y quedarse con el token de Google de A.
  - Ahora el callback no guarda nada: verifica la firma del `state` y redirige a la página con `google_code` + `google_state`.
  - La página, con sesión, llama a `completeGoogleOauth`, que solo canjea el código si el `state` es del usuario logueado.
  - Además, el path de regreso ya no acepta `//dominio`.
  - Tests: `core/tests/test_google_oauth_binding.py`.
  - No se añadió un nonce de un solo uso: la caché es memoria local por proceso, y Google ya invalida cada código tras usarlo.
- [ ] El conector MCP no aplica el `scope` del token en cada llamada (gatea por plan) y el access JWT sigue valiendo hasta que expira aunque se revoque la conexión.

### 2026-11-04: dictado por voz en Loop (sin commit)
Web `frontend/src/hooks/useDictation.ts` · móvil `src/hooks/useDictation.ts`. Botón de micrófono en el compositor de Loop (solo modo `llm`).
- El reconocimiento lo hace el sistema o el navegador, no nuestro backend: Continuity nunca recibe ni guarda audio. A Loop solo le llega el texto que el usuario decide enviar, como cualquier mensaje.
- iOS: `SFSpeechRecognizer`. El audio puede procesarse en el teléfono o en los servidores de Apple (ver nota de abajo).
  - 2026-11-05: si el intento en el dispositivo falla antes de transcribir nada (modelo local del idioma no descargado o Dictado apagado en Ajustes), se reintenta una vez sin `requiresOnDeviceRecognition`, así que en ese caso Apple procesa el audio en sus servidores. Antes el botón no hacía nada.
  - 2026-11-05 (después): ya no se exige `requiresOnDeviceRecognition`. Con el idioma sin descargar, iOS fallaba al instante (1110) y el dictado no servía. Ahora iOS decide: en el equipo si puede, si no en los servidores de Apple (igual que Android con Google).
- Android: el servicio de reconocimiento del sistema (normalmente Google), que puede procesar el audio en sus servidores.
- Web: Web Speech API. En Chrome/Edge el audio va al servicio del navegador (Google/Microsoft). Firefox no la tiene y el botón no aparece.
- Permisos nuevos en móvil: micrófono y reconocimiento de voz (textos en `app.json`, plugin `expo-speech-recognition`).
- [ ] Revisar si la política (`legal.privacy`) debe mencionar el dictado y que lo procesa el proveedor del sistema o navegador.
- [ ] App Store Connect / Play Console: revisar si las etiquetas de privacidad deben declarar "audio" (no lo recogemos nosotros, pero conviene confirmarlo).

### 2026-10-29: móvil guarda los datos en el teléfono (lectura offline)
Móvil `32158ea` (rama `offline-fase-1`). Plan: `docs/plan-offline-movil.md` (fase 1).
- La caché de Apollo (proyectos, tareas, ideas, activities, rutinas, notas, perfil) se guarda en un archivo del sandbox de la app (`documentDirectory/apollo-cache-<userId>.json`, `src/lib/cachePersist.ts`). Antes solo vivía en memoria.
- Se borra al cerrar sesión, al expirar la sesión y al borrar la cuenta (`clearUserData` → `purgePersistedCache`). No se cifra aparte: depende del cifrado en reposo de iOS/Android.
- Sin red y con el token vencido, la app usa la sesión que Supabase ya guardaba en AsyncStorage para saber de quién es la caché; no se guarda nada nuevo de auth.
- Fase 2 (sin commit): los cambios hechos sin red se guardan en una cola en el mismo sandbox (`outbox-<userId>.json`, `src/lib/outbox/queue.ts`) hasta que se envían. Guarda lo que el usuario escribió (títulos, notas, secciones). Se borra al cerrar sesión con la caché; si la sesión se cierra con cambios pendientes, esos cambios se pierden a propósito para no mandarlos con otra cuenta.
- Lo que el servidor rechaza al reconectar (p. ej. por el tope del plan) se queda en el mismo archivo, en la lista "No se pudo guardar", hasta que el usuario lo reintenta o lo descarta. También se borra al cerrar sesión.
- [ ] Revisar si la política (`legal.privacy`, sección de almacenamiento local) debe mencionar que la app móvil guarda una copia de los datos y de los cambios pendientes en el dispositivo.

### 2026-10-28: GA mide el registro (`sign_up`)
Frontend `ab26859`.
- GA (con el mismo consentimiento) se carga también en `/login` (con el banner) y en `/onboarding` (sin banner: solo si ya se aceptó). Nunca en `admon.*`, el dashboard ni el admin.
- Evento `sign_up` con un solo parámetro, `method` (`email` o `google`). No lleva correo, nombre ni id de usuario.
  - Email: al enviar el formulario de registro, solo si Supabase creó la cuenta (un correo ya registrado no cuenta).
  - Google: la primera vez que una cuenta de Google creada hace menos de 30 min llega al onboarding (`SignupTracker`).
- La política (`legal.privacy` en `messages/{en,es}.json`) ya no dice que GA "nunca se carga dentro de la aplicación"; nombra estas pantallas y el evento. Fecha de actualización: 28 de octubre.

### 2026-10-26: política de privacidad reescrita
Frontend `80300b3`.
- Reescrita en `messages/{en,es}.json` a partir de un inventario de lo que recopilan el backend, la web y el móvil.
- Nombra a cada proveedor: Google Analytics, Anthropic (Loop), el conector MCP, Google Tasks/Calendar, el feed iCal, Expo, Resend y RevenueCat (antes decía Stripe).
- Detalla las cookies y el almacenamiento local, quién tiene acceso interno, qué se conserva al borrar la cuenta y cómo ejercer cada derecho (ARCO en la versión en español).

### 2026-10-26: borrado de cuenta completo
Backend `d6de6d4`.
- `deleteAccount` dejaba datos vivos. Ahora borra en la misma transacción todo lo listado en `USER_OWNED_MODELS`, incluidos:
  - Quick Notes y sus secciones.
  - `GraveyardInsight` e `InteractionDay`.
  - Los codes, refresh tokens y eventos OAuth del conector.
  - `EmailSend` y `BugReport`.
- Lo que se conserva por facturación o auditoría queda sin vínculo a la persona:
  - `StoreWebhookEvent`: `app_user_id` vacío y payload reducido a campos contables.
  - `AdminAuditLog`: payload redactado.
  - `Announcement`: se quita el id de la audiencia. Si era el único destinatario, el anuncio se archiva.
- `test_account_deletion.py` falla si aparece un modelo con campo `*user_id*` que no esté ni borrado ni listado como retenido.

### 2026-10-26: notificaciones solo por push
Backend `1f3d211`, frontend `6597579`, móvil `bf5167e`.
- Se retiraron Telegram, WhatsApp/Twilio (nunca tuvo provider) e iCloud CalDAV (nunca tuvo la dependencia).
- Migraciones:
  - `notifications/0016` borra los vínculos y el outbox de Telegram, que guardaba digests completos.
  - `core/0038` borra `ICloudCalendarCredential`.
- `NotificationSettingsType.links` queda deprecado y siempre vacío, para no romper builds viejos de la app.
- Las env vars `TELEGRAM_*` y `TWILIO_*` ya se quitaron de Render.

### 2026-10-26: consentimiento de Google Analytics
Frontend `b6c06c2`.
- GA4 solo se carga en el sitio público y solo después de aceptar el banner (`ConsentBanner`). Usa Consent Mode v2 con todo lo de anuncios en denied.
- No se carga en la app, el admin ni `/oauth/consent` (que lleva `state` y `code_challenge` en la URL).
- El enlace "Preferencias de cookies" del footer reabre el banner. Al retirar el permiso se borran las cookies `_ga*` y la página se recarga.

### 2026-10-26: borrar cuenta desde la web
Frontend `b6c06c2`.
- La sección está en Ajustes → Perfil (`DeleteAccountSection`) y avisa que borrar la cuenta no cancela la suscripción.
- Para confirmar hay que escribir el correo de la cuenta. Después se limpia el almacenamiento de captura y se cierra la sesión.

### 2026-10-26: baja de correos de ciclo de vida
Backend `1346adf`, frontend `b6c06c2`.
- Los correos de bienvenida, inactividad y reenganche llevan:
  - Un enlace de baja firmado (`core/notifications/unsubscribe.py`).
  - Los headers `List-Unsubscribe` + `List-Unsubscribe-Post` (RFC 8058).
- El GET del enlace solo muestra una confirmación; la baja se hace con POST, porque los escáneres de correo abren los enlaces solos.
- Opt-out: el campo `NotificationSettings.lifecycle_emails_enabled` (migración `0017`) tiene su toggle en Ajustes → Notificaciones de la web.
- Los avisos de cuenta (`reclaim_warn`, `reclaim_final`) se envían siempre.

### 2026-10-26: retención y purga
Backend `1346adf`.
- Comando `purge_expired_data` (`core/services/retention.py`), en el cron horario `continuity-notifications-hourly`. Ya está agregado al Start Command en Render.

  | Dato | Plazo | Acción |
  |---|---|---|
  | `Notification.body` / `error` | 90 días | Se vacían (la fila queda para deduplicar) |
  | `EmailSend.error` / `resend_message_id` | 180 días | Se vacían |
  | `StoreWebhookEvent.payload` | 400 días | Se vacía |
  | `BugReport` archivado | 1 año desde `updated_at` | Se borra |
  | `OAuthConnectionEvent` | 1 año | Se borra |

- Los plazos también están en la sección de retención de la política.

### 2026-10-27: limpiar la captura al cerrar sesión (web)
Frontend `cba4a76`.
- `Providers` escucha `SIGNED_OUT` de Supabase y llama a `clearCaptureStorage()`, que borra `continuity:capture-draft` y `continuity:capture-queue`.
- Cubre los tres casos: el botón de cerrar sesión, una sesión expirada y un cierre de sesión en otra pestaña.

### 2026-10-27: pendientes de código
Backend `ffc7389`, frontend `d43f3ea`, móvil `268605f` + `67aa177` (manifest).

- **Payload de RevenueCat mínimo.** `store_webhook` guarda solo `BILLING_EVENT_FIELDS` (`minimal_payload` en `core/billing/store_webhooks.py`): nada de `subscriber_attributes`, aliases ni `app_user_id` dentro del JSON (este sigue en su columna). La migración `billing/0002` recorta las filas ya guardadas. `account_deletion` reutiliza el mismo helper.
- **Terms con RevenueCat.** "Planes, pagos y renovaciones" ya no dice Stripe a secas: Web Billing en la web (tarjetas por Stripe), App Store/Google Play en las apps. Se agregó que las compras de tienda se cancelan y reembolsan en la tienda, y que borrar la cuenta no cancela la suscripción. Fecha: 27 de octubre de 2026.
- **Editar el nombre en la web.** Campo "Nombre" en Ajustes → Perfil (`NameField`, `updateProfile(firstName)`, máx. 50). El móvil ya lo tenía; su límite bajó de 60 a 50 para coincidir con el backend.
- **Borrar conversaciones con Loop.** `DELETE /api/assistant/conversations/<id>/` (`ConversationDetailView`), sin gate de plan: quien bajó a Free puede seguir borrando. En web y móvil, la sección "Tus datos" de Perfil lista las conversaciones guardadas con su botón de borrar (antes no se veían en ningún lado: el chat solo muestra la actual).
- **Export completo.** Query `myDataExport` (`core/services/data_export.py`): perfil, preferencias, notificaciones, plan, categorías, proyectos, notas, tareas, bloqueos, rutinas y ocurrencias, ideas, Quick Notes y secciones, actividad, conversaciones con mensajes, bug reports y eventos del conector. Deja fuera credenciales, tokens push y contadores (`NOT_EXPORTED`, con motivo). `test_data_export.py` falla si un modelo nuevo de `USER_OWNED_MODELS` no está en ninguna de las dos listas. Botón "Descargar mis datos" en "Tus datos" de web (descarga) y móvil (hoja de compartir). El backup del dashboard sigue igual: es para restaurar, no para portabilidad.
- **Móvil: cerrar sesión limpio.** `src/lib/signOut.ts`: el botón da de baja el token push del dispositivo antes de cerrar sesión (después ya no hay sesión). `AuthProvider` borra en cada `SIGNED_OUT` el deviceId, las notificaciones descartadas, la última respuesta a una push y el caché de Apollo. Tema, paleta e idioma se quedan: son del dispositivo y el servidor los reaplica al entrar.
- **Token push con un solo dueño.** `registerPushToken` borra ese token de cualquier otra cuenta: si alguien cerró sesión sin darlo de baja (sesión expirada, sin red), sus avisos ya no llegan al teléfono de quien entra después.
- **Privacy manifest de iOS.** `ios.privacyManifests` en `app.json`: sin tracking; APIs con razón (UserDefaults CA92.1, FileTimestamp C617.1, SystemBootTime 35F9.1, DiskSpace E174.1); datos recopilados, todos ligados a la persona y sin tracking: correo, nombre, user ID, device ID (push), contenido, historial de compras e interacción con el producto. **Es config nativa: requiere un build nuevo, no llega por OTA.**

### 2026-10-27: claves rotadas y sin menciones a Stripe en el sitio
- El dueño rotó la contraseña de Postgres de producción y la API key de Anthropic.
- Frontend `1677966`: el sitio ya no nombra a Stripe. La política dice "RevenueCat y su procesador de tarjetas"; los Terms, solo RevenueCat Web Billing; el demo del landing cambió su decisión de ejemplo. En el admin, los textos dicen cobro/cliente y la tabla de billing muestra el id del cliente en vez del enlace al dashboard de Stripe.
- CMS revisado en producción (solo lectura): ningún blog post, recurso, categoría, página, media ni anuncio menciona a Stripe.
- Móvil `2295685`: los textos de Facturación ya no nombran a Stripe, y las queries de admin piden `billingCustomerId`/`billingTransactionId` (las `stripe*` ya no existían en el backend). Solo JS, pero antes de un OTA hay que revisar el diff de `package.json`/`app.json` contra el último build (ver `continuity-mobile/CLAUDE.md`).

---

### 2026-10-28: correo directo del admin a un usuario
- `adminSendUserEmail` manda un correo escrito a mano por Resend (proveedor ya nombrado en la política).
- Respeta la baja de correos de producto (se rechaza con `OPTED_OUT`) y lleva el pie de baja y los headers `List-Unsubscribe`.
- Asunto y cuerpo se guardan en `AdminAuditLog` (`user.send_email`, `target_type="user"`): el borrado de cuenta ya redacta ese payload. La fila de `EmailSend` se borra con la cuenta.

### 2026-10-28: export de datos con lista blanca de columnas
Backend `58e5502`. Revisando un export real salían un secreto y datos internos. Cambios en `core/services/data_export.py`:
- **Columnas por lista blanca** (`FIELDS`); lo que se deja fuera va en `OMITTED_FIELDS` con su motivo. `test_data_export.py` falla si una columna de un modelo exportado no está en ninguna de las dos, así una columna nueva ya no sale por omisión.
- **Fuera:** `calendar_feed_token` (daba acceso al feed de calendario), `is_admin`, flags de billing exento y beta, ids de sync (`google_task_id`, `calendar_event_id`, `client_token`, `parked_due_*`), estado de triaje de bug reports, `client_id` OAuth e ids secuenciales (revelaban volumen de la plataforma).
- **Conversaciones con Loop:** cada mensaje sale como `{role, text, created}`. Fuera los bloques `tool_use`/`tool_result`, el modelo, el `stop_reason` y los conteos de tokens y caché; lo que hicieron las tools ya está en `activity`.
- **Eventos del conector:** sin `token_refreshed` (uno por cada vida del token, mostraba la cadencia); quedan autorizar y revocar.
- **Correo:** `myDataExport` ahora incluye el email de la cuenta (Supabase auth, best-effort; si falla sale vacío).

### 2026-10-28: respaldo y restauración en el servidor
- **Un solo formato.** "Respaldo y restauración" de la web descarga el mismo JSON que `myDataExport`; ya no arma el archivo en el navegador con lo que tenía cargado el dashboard.
- **Restaurar es una mutation** (`restoreBackup`, `core/services/backup_restore.py`), en una transacción: o entra todo o nada. Antes eran cientos de mutations desde el navegador que chocaban con el rate limit (120/min) y en "reemplazar" podían borrar la cuenta sin restaurarla.
- **Aislamiento:** cada fila restaurada recibe un id nuevo y las referencias se remapean; un archivo no puede tocar filas de otra cuenta. Se restaura solo contenido (no ajustes, conversaciones ni datos de billing).
- Respeta los cupos del plan (si el respaldo los rebasa, no escribe nada) y acepta los respaldos viejos del cliente.
- `DATA_UPLOAD_MAX_MEMORY_SIZE` subió a 10 MB para que quepa el archivo.
- Móvil: se borró `useBackup.ts`, que no usaba ninguna pantalla y tenía la lógica vieja, y sus textos `modals.backup`.

## Pendiente

### Lo hace el dueño (fuera del código)
- [x] Borrar el bot de Telegram en BotFather (2026-10-27).
- [x] `DATABASE_URL` con la contraseña nueva en todos los servicios de Render y la IP de Render desbloqueada en Supabase (2026-10-27).
- [x] Responsable del tratamiento en la política (2026-10-29, frontend `b74d2bb`): Alfredo Gutiérrez, persona física, contacto hello@continuu.it. **Sin domicilio, por decisión del dueño**, aunque la LFPDPPP lo pide; si se quiere cumplir del todo, basta una oficina virtual. Llevarlo a la revisión legal.
- [x] GA4 no carga en `admon.continuu.it`: verificado por el dueño (2026-10-29).
- [x] Regiones confirmadas (2026-10-27): Supabase `us-east-2` (Ohio) y Render Oregon (US West). Las dos están en EE. UU., así que la sección de transferencias ("incluido Estados Unidos") ya es correcta.
- [ ] DPA con los proveedores (investigado 2026-10-29):
  - Ya incluidos al aceptar sus términos, solo guardar copia: Supabase y Vercel (ver abajo), Render (render.com/dpa), Anthropic (Commercial Terms), RevenueCat (revenuecat.com/dpa) y Resend (resend.com/legal/dpa, pre-firmado).
  - Supabase: ya incluido en sus Terms; no hace falta firmar nada (confirmado en Organization → Legal Documents, 2026-10-29). El Supabase Assistant está en Disabled: no comparte datos de la base con terceros.
  - Vercel: plan Pro activo (confirmado 2026-10-29), así que el DPA aplica (vercel.com/legal/dpa); no hace falta firmar nada.
  - Expo: no publica un DPA. Solicitado el 2026-10-29 por el formulario expo.dev/contact (tema Other, "Legal / Privacy"); esperando respuesta. Subprocesadores: expo.dev/privacy/subprocessors.
  - Google Analytics: Términos del Tratamiento de Datos aceptados el 2026-05-25. El 2026-10-29 se desmarcaron "Productos y servicios de Google" y "Contribuciones al modelo": Google ya no usa los datos de los visitantes para sus fines. Contacto de privacidad en la ATD: hello@continuu.it.
- [ ] Llenar las App Privacy labels (App Store) y el Data safety (Google Play) de acuerdo con la política.
- [ ] Revisión legal de la política y de los Terms con un abogado.

### Código
Nada pendiente.

### Sin verificar
- Borrar cuenta y el cierre de sesión en la web con una sesión real (solo tsc y tests).
- "Tus datos" (web y móvil), el nombre en la web y el cierre de sesión del móvil: probados con tests, tsc y `expo export`, no con una sesión real ni en un dispositivo.
- El privacy manifest solo se valida al subir un build a App Store Connect.
- Las App Privacy labels de App Store Connect deben coincidir con el manifest (tarea del dueño).
