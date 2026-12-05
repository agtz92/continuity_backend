# Backend — notas para agentes

> **Pagos, precios y suscripciones — fuente de verdad:** [Integración de pagos web y móvil](docs/integracion-pagos-web-y-movil.md).
> Lo que este documento diga sobre Stripe, cobros, planes de pago o tiendas es
> contexto; ante cualquier diferencia, manda ese.

> **Privacidad y manejo de datos:** bitácora viva de lo hecho y lo pendiente en
> [PRIVACIDAD_CAMBIOS.md](PRIVACIDAD_CAMBIOS.md) (backend, web y móvil). Actualízala al
> cerrar o agregar algo de ese trabajo.

Django + Strawberry GraphQL. Auth Supabase JWT (`core/auth.py` → `info.context.user_id`).
El schema raíz fusiona las apps con `merge_types()` en `core/schema.py`. Admin gateado por
`_admin_user_id(info)` (`core/admin_api/permissions.py`) + auditoría `audit_record(...)`
(`core/admin_api/audit.py`). Migraciones contra Postgres de Supabase (`DATABASE_URL`).

## Señales en vivo (Supabase Realtime) — triggers en cada escritura

Web y móvil se actualizan sin recargar gracias a un trigger AFTER INSERT/UPDATE/DELETE que
llama a `public.notify_user_change()` y manda un broadcast al canal privado `user:<user_id>`
con `{table, op}` (nada de datos: el cliente vuelve a pedir por GraphQL). Clientes:
`frontend/src/hooks/useLiveInvalidation.ts` y `continuity-mobile/src/hooks/useLiveSync.ts`.

- **Dónde:** `core/migrations/0036_live_change_signals.py` (función, política de
  `realtime.messages` y triggers en 11 tablas de `core`) y
  `core/notifications/migrations/0015_live_settings_signal.py` (preferencias: tema, paleta, idioma).
- **Canal `admin`** (`core/migrations/0037_live_admin_signals.py`): `notify_admin_change()` en
  `feedback_bugreport`, `billing_storewebhookevent`, `admin_api_adminauditlog` y
  `assistant_accountprofile`. Este último se actualiza en **cada** escritura del usuario
  (`bump_context_version`), así que su trigger de UPDATE lleva `WHEN` sobre las columnas que pinta
  el admin (plan, billing, beta, `is_admin`). Si el admin empieza a mostrar otra columna, agrégala
  ahí. La política usa `public.live_is_admin()` (security definer) porque el rol del usuario no
  puede leer `assistant_accountprofile`.
- **Corren dentro de CADA escritura.** Por eso el `realtime.send` va en
  `exception when others then null`: si Realtime falla, la escritura del usuario se guarda igual.
  No quites ese bloque.
- **Tabla nueva que el usuario ve en web o móvil** → añádele su trigger en una migración nueva
  (`after insert or update or delete … execute function public.notify_user_change()`); necesita
  columna `user_id`. Sin trigger, sus cambios solo se ven al recargar o con el polling de respaldo.
  Fuera a propósito: `core_interactionday` (se escribe en cada mutation) y credenciales/OAuth.
- **Proceso masivo** (restore, importación): `set local app.live_off = '1'` en la transacción apaga
  los avisos.
- **Apagado de emergencia, sin deploy** (SQL editor de Supabase):
  `alter table public.core_task disable trigger core_task_live;` — uno por tabla.
- `realtime.messages` está particionada por día y **las particiones las crea el servicio de
  Realtime** cuando hay clientes conectados. Sin clientes, `realtime.send` falla en silencio (lo
  absorbe el `exception`). No crees particiones a mano.

**Deploy en Render:** el Build Command del servicio (configurado a mano en el dashboard, no en
`render.yaml` ni en `build.sh`) es `pip install -r requirements.txt && python manage.py migrate --no-input`.
Hasta el 2026-10-19 era solo `pip install` y **ninguna migración corría en Render**.
El Start Command debe ser solo `gunicorn continuity.wsgi:application`: worker class, workers,
hilos y timeout viven en `gunicorn.conf.py` y se ajustan con las env vars `WEB_CONCURRENCY`
(default 2) y `GUNICORN_THREADS` (default 8). Cualquier flag en el comando pisa ese archivo.
Peticiones simultáneas = workers × hilos = conexiones máximas a Postgres.
**CSP:** `core/security_headers.py` pone `Content-Security-Policy` a toda respuesta (estricta
para la API, otra para `/admin/`). Una página HTML nueva que cargue algo externo necesita
ajustar esa política. Si una
migración falla, el build falla y sigue sirviendo la versión anterior. Ojo: el `.env` local apunta a
la base de producción; un `migrate` en tu máquina la toca directo.

## `dashboardDelta` — reconciliar sin bajar el dashboard

`dashboard_delta(since)` (`core/schema.py`, servicio `services/dashboard.get_dashboard_delta`)
devuelve **todos los proyectos** con sus derivados (`blockedSince` desde tareas abiertas +
blockers) y las activities con `created >= since` (tope 200). Web y móvil lo piden tras sus
propias escrituras en vez de relanzar `dashboard` (~10 consultas). Si cambias qué deriva el
servidor al escribir (un campo de proyecto, una tabla nueva con efectos en otras), revisa que el
delta lo cubra o que el cliente caiga al refetch completo. **Desplegar backend antes que los
clientes** (sin el campo, los clientes caen al refetch completo, que es lo de antes). Tests:
`core/tests/test_dashboard_delta.py`.

## Ventana de tareas completadas (`doneTaskDays`)

`dashboard(doneTaskDays: N)` trae **todas las abiertas** y solo las completadas de los últimos N
días (web y móvil piden 30). Las completadas no tienen tope en ningún plan y nunca se borran: sin
ventana el dashboard crecía con cada palomeo. Las de antes (y las sin `completed_at`) se cuentan
por proyecto en `Project.olderDoneCount` / `olderDoneEffortHours` (un GROUP BY, también en
`dashboardDelta(doneTaskDays:)`) y se listan con `completedTasks(before, projectId, offset,
limit)`. **Esos dos campos valen 0 fuera del dashboard/delta**: no los pidas en mutations de
edición de proyecto. Sin el argumento todo sigue como antes (clientes viejos). Tests:
`core/tests/test_done_task_window.py`.

## Estructura del schema de `core` (tras el refactor de modularidad)

`core/schema.py` quedó como **ensamblaje**: `class Query` + `merge_types` + `schema`.
Los demás trozos viven en módulos dedicados (re-importados con `import *`):
- **Tipos e inputs GraphQL** → `core/schema_types.py` (también `AnalyticsRange` y el
  conversor `_to_analytics_gql`). **Aquí va un tipo/input nuevo.**
- **Mutations** (`class Mutation`, 58 mutations) → `core/schema_mutations.py`. **Aquí va
  una mutation nueva** (decorada con `@gql_error_handler` para NotFound/Quota).
- **Helpers de error/auth** (`_user_id`, `_quota_error`, `_closure_error`,
  `gql_error_handler`) → `core/schema_helpers.py`.
- Admin: tipos en `core/admin_api/types.py`. Resolvers partidos por área y
  re-fusionados con `merge_types` en `admin_api/schema.py` (que expone
  `AdminQuery`/`AdminMutation`): **usuarios + helpers** en `schema.py`, **billing**
  en `schema_billing.py`, **sistema** (jobs/stats/audit/MCP) en `schema_system.py`.
  Beta sigue en `beta_schema.py`.
- CMS admin: tipos en `core/cms/types.py`, **lógica de negocio en `core/cms/services.py`**
  (ORM + validación de slug/path + `render_tiptap` + auditoría; get/create/update/publish/
  delete por entidad). Los resolvers de `cms/schema_admin.py` son finos:
  autorizan → `services.*` → `AdminX.from_model`. **Aquí (services.py) va lógica nueva del CMS.**
- Tools del asistente: parsers de fecha en `core/assistant/tools/datetime_utils.py`.
  Las **write tools** (tier `llm` — studio/admin) viven en el paquete
  `core/assistant/tools/write/` (un módulo por dominio: `projects`/`tasks`/`routines`/
  `notes`/`ideas`/`categories`/`quick_notes`); su `__init__.py` importa cada submódulo
  para disparar el registro `@tool`. **Una write tool nueva** va en el módulo de su
  dominio (no en un único archivo) y se declara `plan_required=WRITE_TIER`, nunca con
  un nombre de plan literal.

## Los tres asistentes (`core/assistant/tiers.py`)

**`assistant_mode(plan)` es la única fuente de verdad** de qué puede hacer Loop en cada
plan. Antes la regla estaba repetida en seis sitios que no se hablaban; ahora todo cuelga
de aquí y `/usage/` la devuelve como `assistant_mode` para que web y móvil la **lean** en
vez de deducirla del `plan`.

| modo | planes | qué es |
|---|---|---|
| `none` | free | sin asistente. `/chat/` y `/actions/` responden 403 `plan_required`. El cliente pinta un cartel. |
| `canned` | pro | catálogo determinista (`core/assistant/canned.py`). **Nunca llama a Anthropic**: consulta `core.services.*` y renderiza plantillas en el servidor, en el locale del usuario. No gasta cupo. Las consultas de `HINTED_ACTIONS` devuelven además `studio_hint` (qué haría Studio con esa respuesta; `None` si la respuesta está vacía), que **no se persiste**. Cada frase debe poder cumplirla una write tool real. |
| `llm` | studio, admin | el chat real: Anthropic, tools, escritura. También gatea `/parse-capture/`. |

- **`WRITE_TIER`** (misma constante) es el `plan_required` de las 32 mutating tools.
- **El conector MCP NO sigue esta regla.** `core/mcp/policy.py` filtra por `Tool.mutates`,
  así que re-tierar el asistente **no** mueve el conector: son dos políticas, cámbialas
  por separado y a propósito. Hoy: free/basic/pro leen (+ `set_project_priority`),
  studio/admin escriben. Las claves personales `cty_…` (`core/services/mcp_tokens.py`,
  para conectores custom de Meta Muse) llegan con `request.mcp_scope="read"` y solo ven
  tools con `mutates=False`, sea cual sea el plan. Las de alcance `write` (solo Studio/Admin,
  caducan a 30/90/365 días) ven todo menos `delete_*` y no pueden matar/archivar proyectos; encima sigue
  aplicando la política del plan, y sus cambios tienen límite propio (`MCP_KEY_WRITE_RATE`).
- **Modelo profundo (Sonnet):** no hay botón ni campo en el request. Lo decide el servidor
  con tres condiciones — el switch `assistant_deep_enabled` de `app_config` (visible solo
  en `/admin/beta`), el tier `llm`, y el cupo diario de `DEEP_DAILY_CAP_BY_PLAN`. Añadir
  una key a `app_config.DEFAULTS` es todo lo que hace falta para que aparezca en el admin.
- **Quedarse sin presupuesto de tools no es un error.** `run_turn_iter` gasta una llamada
  más *sin tools* para que el modelo cierre el turno diciendo qué alcanzó a hacer
  (`stop_reason="tool_budget_closed"`, evento SSE `budget_exhausted`). No vuelvas a
  meter un `yield ("error", ...)` ahí: deja escrituras a medias sin nombrar.
- **La bandera de cancelación muere con su turno.** `ChatView` la borra al empezar y en un
  `finally`. Si se toca ese flujo, los tests de `core/assistant/tests/test_stalls.py`
  son los que impiden que vuelva el bug de "Stop y el siguiente mensaje no arranca".
- **Los mensajes se persisten MIENTRAS pasa el turno, no al final** (`on_append` →
  `_persist` en `ChatView`). No lo "ordenes" juntando todo en un bucle al cierre: las
  tools ya escribieron en la BD cuando el stream se corta, así que persistir al final
  dejaba al usuario con un proyecto y ocho tareas reales y una conversación que nunca
  mencionó haberlos creado. Un stream cortado ahora pierde como mucho la cola, y los
  `tool_use` huérfanos que queden los limpia `_trim_to_pair_clean` al leer.
- **El cable nunca queda mudo.** `_stream_turn` emite `tool_use_pending {name}` al abrir un
  bloque `tool_use` y un `ping` (comentario SSE `: ping`) tras 10 s o 200 eventos del SDK sin
  reenviar nada; las tools corren vía `_call_with_keepalive` (hilo auxiliar que **comparte la
  conexión de BD** del request y siempre hace `join`). Sin esto, un `tool_use` largo dejaba
  ~60 s de silencio y el proxy cortaba el turno. Los clientes lanzan `StreamCutError` si el
  stream cierra sin `done` y recargan `/conversations/<id>/messages/`.
- **Truncar en `max_tokens` a mitad de un `tool_use` no termina el turno.** Se guarda el
  texto (o un placeholder si no había prosa), se tiran las llamadas inejecutables y se añade
  un mensaje `user` "se cortó antes de ejecutar X; repítelo en ≤2 llamadas por respuesta".
  Máx. `MAX_TRUNCATION_RETRIES` (2), que gastan presupuesto; al agotarlos vuelve el `error`.
  La instrucción **no** se persiste: al releer quedan dos filas `assistant` seguidas, que la
  API fusiona.
- **Anunciar y cerrar recibe un empujón.** Si un `end_turn` sin tools termina en `:` o su
  último párrafo dice "voy a / déjame / procedo / I'll / let me" (salvo "let me know"), y no
  acaba en `?`, se hace **una** llamada extra por turno pidiendo ejecutar o preguntar
  (`_announces_without_acting`, `NUDGE_INSTRUCTION`). El system prompt lo prohíbe de origen y
  la regla 5 de brainstorming exige cerrar con la pregunta de aprobación.
- **Errores transitorios de Anthropic se reintentan** (`_stream_with_retry`):
  `OverloadedError`/`APIConnectionError`/`APITimeoutError`/`InternalServerError`/
  `RateLimitError`, comparados por nombre de clase, con `RETRY_BACKOFF_SECONDS` (1 s, 3 s).
  **Solo si ese intento no emitió texto**; si ya salió prosa, reintentar la duplicaría y el
  error sube como antes.
- Pruebas de todo lo anterior: `core/assistant/tests/test_unfinished_turns.py`.
- **Cada turno deja escrito cómo terminó en la fila del USUARIO** (`Message.stop_reason`:
  `end_turn` · `tool_budget_closed` · `cancelled` · `error:<Clase>` · `cut`). Lo sella
  `_stamp_outcome` desde el `finally` de `ChatView`. Antes, un turno que moría antes de la
  primera fila del asistente no dejaba rastro (así pasaron 32 sin que nadie los viera).
  Turnos con problemas: `select stop_reason, count(*) from assistant_message where
  role='user' and created > now() - interval '7 days' group by 1;`
- **El historial se cuenta en turnos, no en filas** (`ASSISTANT_MAX_HISTORY_TURNS`), y los
  `tool_result` viejos se compactan sin borrarlos (borrar uno huerfaniza su `tool_use` y
  devuelve 400).

**Cohorte beta:** se enrola en `studio` (no `pro`), porque el chat conversacional vive
ahí. Los ya inscritos se mueven con `python manage.py migrate_beta_to_studio --dry-run`.
Detalle del refactor: `AUDITORIA_CODIGO.md`.

## CMS público (`core/cms`) — schema sin auth para el sitio de marketing

`core/cms/schema_public.py` expone solo lecturas de contenido **PUBLISHED** (blog, help
resources/categories, pages) en `/public-graphql/`, sin JWT, para que el sitio (continuu.it) lo
consuma por SSR/ISR. El frontend lo trae estático pasando un `locale` explícito por ruta (no por
cookie) — ver `docs/marketing-performance.md` y `frontend/CLAUDE.md`.

**Performance — invariantes al tocar estos resolvers:**
- Las queries de **lista** (`publicBlogPosts`, `publicHelpResources`) hacen
  `.defer("content_html", "content_json")` y serializan con `include_content=False`. El cuerpo
  (`content_html`) puede pesar mucho; traerlo en listas infla el payload. **No** leas `m.content_html`
  en el path de lista: sobre un queryset diferido dispara una query por fila (N+1).
- Las queries de **detalle** (`publicBlogPost`, `publicHelpResource`, `publicPage`) sí traen el cuerpo.
- `publicHelpCategories` usa `annotate(Count("resources", filter=Q(status=PUBLISHED)))` para contar
  publicados en **una** query (antes era un `COUNT` por categoría → N+1). Mantenerlo así.
- Tests: `core/cms/tests/test_help_resources.py`, `test_admin_cms.py`.

## Respaldo y restauración (`core/services/backup_restore.py`)

El respaldo de la web **es** el JSON de `myDataExport` (`data_export.py`). `restoreBackup(data, mode)`
lo aplica en **una transacción** con `app.live_off`: ids nuevos y referencias remapeadas (un archivo
nunca toca filas de otra cuenta), `merge` salta ids que ya existen en la cuenta y empata categorías
por nombre, `replace` borra antes solo los tipos que trae el archivo. Conserva `created`/`updated_at`
(`bulk_create` + `bulk_update`, porque `auto_now` los pisa). Cupos: cuenta antes y después y revierte
si el respaldo rebasó un tope. Acepta los respaldos viejos del cliente (camelCase).
- **Modelo nuevo de contenido** → añádelo a `SECTIONS` del servicio (con sus FKs) además de a
  `data_export.FIELDS`; si no, se exporta pero no se restaura.
- Tests: `core/tests/test_backup_restore.py`.

## Onboarding — pasos

`core/services/onboarding.py` define `TOTAL_STEPS` (hoy **5**: nombre · tema ·
avatar · plan · personalizar Today). La finalización se rige por `status`
(`COMPLETED`/`SKIPPED`), **no** por el conteo de pasos, así que bumpear
`TOTAL_STEPS` no afecta a usuarios existentes ni requiere migración. Detalle del
paso 5: `../frontend/docs/onboarding-paso5-personalizar-today.md`.

**`onboardingState` provisiona el `AccountProfile`.** El resolver (`core/schema.py`)
llama `get_or_create_profile(uid)` (de `core/assistant/quotas.py`) en vez de solo
leer el perfil. Esto asegura que la decisión de enrolamiento beta
(`is_billing_exempt`/`plan="studio"`, gateada por el cupo de `app_config`) ya corrió
cuando el paso 4 del onboarding decide qué pantalla mostrar (elegir plan vs.
"indultado"). Antes el resolver solo hacía `filter().first()`, así que un usuario
nuevo cuyo primer request era el onboarding veía `is_billing_exempt=False` hasta
que algún request al assistant creaba el perfil — race que mostraba la pantalla
equivocada al azar. Cuando se quite la auto-exención, el flag quedará en `False` y
el paso 4 mostrará el selector de plan correctamente.

## App `core/feedback` — buzón de bug reports (usuario → admin, one-way)

Reportes de bugs que el usuario manda desde web o app y caen en un **inbox de admin**.
Canal de **un solo sentido**: no hay respuestas. Invariante de diseño — **no** agregar
mutaciones admin→usuario ni campos de respuesta.

- **Modelo:** `core/feedback/models.py` → `BugReport` (`user_id`, `topic`, `message`,
  `platform` web|app, `status` new|read|archived, `created`, `updated_at`). El **email NO se
  guarda** aquí: vive en Supabase auth y se resuelve on-demand en la query admin con
  `get_users_map` (mismo patrón que `adminUsers`/`adminSubscribers`; best-effort, queda "" si
  no hay service role key).
- **Schema:** `core/feedback/schema.py`.
  - Usuario: `submitBugReport(data: BugReportInput!) -> Boolean` (`FeedbackMutation`). Valida
    longitudes (topic ≤120, message ≤4000) y aplica un **throttle** suave por DB
    (`RATE_LIMIT_PER_HOUR = 10` por usuario/hora).
  - Admin: `adminBugReports(page, perPage, status)`, `adminBugReportsUnreadCount`
    (`AdminFeedbackQuery`); `adminBugReportSetStatus(id, status)`, `adminBugReportDelete(id)`
    (`AdminFeedbackMutation`, con `audit_record` acción `feedback.set_status` / `feedback.delete`,
    `target_type="bug_report"`).
  - Los métodos Python de las mutaciones admin se llaman `admin_bug_report_*` (no `set_status`
    /`delete` a secas) para evitar el `UserWarning: Mutation has overridden fields` al fusionar
    con announcements, que usa esos mismos nombres.
- **Registro:** `INSTALLED_APPS` (`core.feedback.apps.FeedbackConfig`) + tipos añadidos a los
  `merge_types("Query"/"Mutation", ...)` en `core/schema.py`.

Clientes: web `continuity/frontend` (`/report-bug` + inbox `/admin/feedback`), móvil
`continuity-mobile` (pantalla `(more)/report-bug`, solo envío). La lista de temas vive en cada
cliente (`bugTopics.ts`) y debe mantenerse en sync; el backend guarda `topic` como texto plano.

## Quick Notes — cuaderno tipo Notion (notas con secciones plegables)

Notas top-level **categorizables** y **opcionalmente ligadas a un proyecto** (o sueltas),
cada una con una lista ordenable de **secciones plegables** (toggles tipo Notion). Distinto
de `Idea` (captura plana) y de `ProjectNote` (sub-notas encerradas en un proyecto). Plan,
wireframes y detalle: `docs/quick-notes/PLAN.md`.

- **Modelos** (`core/models.py`, ambos heredan de `TimestampedModel`):
  - `QuickNote` → `title`, `category` (FK `Category`, `SET_NULL`), `project` (FK `Project`,
    `SET_NULL`), `pinned`, `updated_at`. `SET_NULL` en ambos FKs: borrar categoría/proyecto
    **no** borra la nota. Orden `["-pinned", "-updated_at"]`.
  - `NoteSection` → `note` (FK `QuickNote`, `CASCADE`), `heading`, `body` (markdown libre),
    `position`, `collapsed`, `updated_at`. Orden `["position", "created"]`.
- **Servicio:** `core/services/quick_notes.py`. CRUD de nota + secciones, `set_pin`,
  `reorder_sections(note_id, ordered_ids)`. Editar/añadir/borrar secciones hace
  `_touch_note` (bump de `updated_at` de la nota para que flote arriba). Valida que
  `category`/`project` referenciados sean del mismo `user_id`. Dispara `log_event` y
  `bump_context_version` igual que ideas.
- **Schema** (repartido tras el refactor — ver "Estructura del schema" arriba):
  tipos `QuickNote`/`NoteSection` e inputs `QuickNoteInput`
  (`title/categoryId/projectId/pinned`) y `NoteSectionInput` (`heading/body/position/collapsed`)
  en `core/schema_types.py`; queries `quickNotes(search, categoryId, projectId, pinned)` y
  `quickNote(id)` en `core/schema.py` (`class Query`) — **fuera del `dashboard`** (se cargan
  lazy al abrir Notes; los cuerpos pueden ser grandes); mutations `createQuickNote`,
  `updateQuickNote`, `setQuickNotePinned`, `deleteQuickNote`, `addNoteSection`,
  `updateNoteSection`, `deleteNoteSection`, `reorderNoteSections` en `core/schema_mutations.py`.
- **Quotas** (`core/quotas.py`): `quick_notes` (Free 50 / Pro 1000 / Studio·Admin ∞) y
  `sections_per_note` (Free 20 / resto ∞). Para `sections_per_note`, `_count` recibe el
  id de la nota por el parámetro `project_id` de `check_entity_quota` (slot genérico de "padre").
  `quick_notes` **no** es kind bloqueante (igual que `notes_per_project`).
- **Activity:** `ActivityKind.QUICK_NOTE_CREATED` / `QUICK_NOTE_DELETED` → aparecen en el Log
  de ambos clientes (icono `NotebookPen`, i18n `views.log.entries.quickNote*`).
- **Migración:** `core/migrations/0020_*` (crea ambas tablas; aditiva). **Tests:**
  `core/tests/test_quick_notes.py`.

### Integración con el onboarding
- **Seed** (`core/services/seed.py` → `_create_example_content`): los usuarios **nuevos**
  reciben una nota de ejemplo "How to use Notes" con 2 secciones (la 2ª `collapsed=True`)
  junto al proyecto/tareas/rutina/idea de ejemplo. Idempotente (no re-siembra). Test en
  `core/tests/test_seed.py`.
- El **tour** (paso de Notes) y la **vista**/pantallas viven en los clientes — ver sus
  `CLAUDE.md`. No se tocó `TOTAL_STEPS` (es un paso del tour, no del onboarding).

## Beta lifecycle (cohorte beta vs exención de billing)

Separa **`beta_cohort`** (ocupa cupo, lifetime deal) de **`is_billing_exempt`** (no se le
cobra), ambos en `AccountProfile`. El signup (`quotas.py:_apply_enrollment_decision`) enrola
según `beta_enrollment_open` + cupo. Welcome + secuencia de inactividad (tiers
fantasma/breve/establecido, ventana rodante) van por **Resend** bilingüe (en/es por
`NotificationSettings.locale`), con idempotencia en `EmailSend` y `dry_run` (default true).
Cron diario `run_beta_lifecycle` (Render 15:00 UTC) clasifica y reclama cupos; admin en
`core/admin_api/beta_schema.py` + `/admin/beta`. Ojo: la inactividad usa `significant_events_q()`
que **excluye** el auto-stall de Graveyard (si no, resetearía el reloj). Config en `app_config`.

**Detalle completo:** [`docs/beta-lifecycle.md`](docs/beta-lifecycle.md).


## Índices calientes de Task y CPU del dashboard

- `Task` tiene tres índices para las lecturas del dashboard (migración `0042`, creados
  `CONCURRENTLY`; en SQLite el SQL es no-op y solo cambia el estado): abiertas
  `(user_id, due_date, -created) WHERE NOT done`, hechas
  `(user_id, completed_at DESC NULLS LAST, -created) WHERE done` y `(user_id, project_id, done)`.
  Para que se usen, filtra con OR positivo (`Q(done=False) | Q(done=True, completed_at__gte=w)`),
  no con `exclude(...)`.
- "Atorado" por proyecto: `cooling.blocked_since_by_project` (una pasada sobre las tareas).
  No vuelvas a llamar `project_blocked_since` dentro de un loop de proyectos: es O(P×T).
- JWT: `verify_supabase_jwt` mira el `alg` del header; los HS256 no consultan el JWKS (PyJWKClient
  lo vuelve a bajar por HTTP en cada `kid` desconocido).
- `core/tests/test_migrations_in_sync.py` falla si un cambio de modelo no tiene migración.
- Análisis completo y siguientes fases: `continuity/ANALISIS_CARGA_DATOS.md`.

## Notas de bitácora fuera del dashboard (`allNotes`)

`dashboard(activityDays, doneTaskDays, allNotes)` y `dashboardDelta(..., activityDays, allNotes)`:
con `allNotes: false` las notas (`Activity.kind=note`) se recortan a la ventana de
`activityDays` como el resto de activities, y las anteriores se cuentan por proyecto en
`Project.olderNoteCount` (`older_notes_by_project`, un GROUP BY). Los clientes las piden con
`activity(projectId, kinds: ["note"], until)`. El default `allNotes: true` mantiene el
comportamiento viejo (todas las notas) para clientes sin actualizar. El delta **debe** recibir
los mismos argumentos que el dashboard: los proyectos que devuelve reemplazan a los cacheados y
sin ellos `olderNoteCount` volvería en 0.

## CPU por petición: caché de parseo/validación y ejecución síncrona

`core/schema.py` arma el schema con `ParserCache` + `ValidationCache` (los clientes mandan
siempre los mismos documentos) y `execution_context_class=SyncExecutionContext`, que responde
"no" a `is_awaitable` en cada campo (graphql-core lo pregunta >600 000 veces en un dashboard
grande). Medido en local: dashboard promedio 103 → 84 ms, 10× 721 → 655 ms. **Si se agrega un
resolver `async` o una vista asíncrona, quitar `SyncExecutionContext`.** Lo que queda del costo
es la resolución campo por campo de graphql-core (~75 %): se baja con menos filas/campos o
evitando la respuesta (ver `ANALISIS_CARGA_DATOS.md`, 1.1).

## Reflexión y patrón del cementerio (`core/services/autopsy.py`)

Se generan **en un hilo después del commit** (`schedule_on_kill`): las llamadas al modelo retenían
la respuesta del Kill varios segundos. Se guardan en cada idioma (`killed_ai_reflection_i18n`,
`GraveyardInsight.body_i18n`) y GraphQL devuelve el de `NotificationSettings.locale`; la columna de
texto es el original y el respaldo. Textos anteriores: `manage.py translate_reflections <user_id>`
(llama al modelo; un usuario a la vez, con `--dry-run`).

## Permiso para mandar datos a Anthropic (`core/assistant/consent.py`)

`NotificationSettings.ai_consent`: `None` (nunca se preguntó) · `True` · `False` (retirado). Retirado
bloquea todo lo que llama al modelo (chat, parse-capture, reflexión), en cualquier canal. La app móvil
pregunta antes de mandar nada (App Review 5.1.2(i)); desde móvil la reflexión del cementerio exige
`True`. **Una llamada nueva a Anthropic debe pasar por aquí.**
