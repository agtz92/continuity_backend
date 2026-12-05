# Propuesta: conector de Continuity para Meta Muse

> Estado (2026-12-04): **§0 implementado y en producción** (claves de lectura). Claves de
> **escritura para Studio** implementadas (crear y editar; sin borrar ni matar/archivar hasta que exista la papelera).
> El resto (conector en el directorio de Meta) sigue como propuesta.
> Base: el conector MCP para Claude ya en vivo — ver [`../mcp-connector/PLAN.md`](../mcp-connector/PLAN.md).

## 0. Atajo: conector custom de solo lectura (sin revisión de Meta)

Muse **sí tiene conectores custom**, pero no como Claude (pegar URL + OAuth). Se crean **desde el
chat**: le pides a Muse que cree un conector, le das nombre, transporte (Streamable HTTP), URL
pública HTTPS y método de auth; Muse escribe el cliente en su VM en la nube de Meta y guarda la
credencial en su *Secure Credentials Store*. Meta no revisa los conectores custom.

- **Auth que funciona:** API key / Bearer estático. El OAuth en custom es poco fiable (pide
  `client_id` a mano, tokens de ~1 h sin refresh, ventanas que no cierran).
- **Lo que nos falta:** `/mcp/` solo acepta nuestro access token OAuth (1 h) o un JWT de Supabase
  (también ~1 h). No hay credencial de larga vida.

**Cambio mínimo — tokens personales de conector (solo lectura):**
1. Modelo `McpPersonalToken` (`user_id`, `name`, `prefix`, `token_hash`, `scope="read"`,
   `created`, `last_used_at`, `expires_at`, `revoked_at`). Formato `cty_<aleatorio>`; se guarda
   solo el hash; se muestra una vez.
2. `core/mcp/authz.py`: si el Bearer empieza con `cty_`, buscar por hash → `user_id`, marcar
   `request.mcp_scope = "read"`.
3. `core/mcp/policy.py`: con scope `read`, filtrar a tools con `mutates=False` en `tools/list` y
   rechazar el resto en `tools/call` (sin importar el plan).
4. Ajustes → Plugins: crear / listar / revocar tokens (con caducidad 30/90/365 días), auditoría en
   `OAuthConnectionEvent`, rate-limit existente.
5. Aviso de privacidad al crear el token (Meta puede usar lo que lea Muse) + `PRIVACIDAD_CAMBIOS.md`.

**Uso en Muse** (app, no WhatsApp): *"Crea un conector custom llamado Continuity para el servidor
MCP en https://<backend>/mcp/ con Streamable HTTP y autenticación Bearer"* → pegar el token en el
prompt seguro (nunca en el chat) → *"lista las tools y llama a get_dashboard_summary"*.

Sirve también para otros clientes que solo aceptan API key (Muse Code, scripts). Limitación: Muse
solo está disponible en EE. UU./Canadá; desde otro país puede no aparecer la app.

Muse confirmó en su propia respuesta que acepta API key u OAuth 2.0 por enlace seguro, que la
clave nunca va en el chat, y que prueba el conector con una lectura real antes de darlo por listo.
No permite conectores custom para cuentas bancarias/wallets ni login con contraseña o cookie.

**Implementado:**
```
core/models.py                         # McpPersonalToken
core/migrations/0044_mcp_personal_token.py   # tabla + RLS
core/services/mcp_tokens.py            # create / list / revoke / resolve (hash, caducidad, tope 10)
core/mcp/authz.py                      # Bearer cty_… → user_id + request.mcp_scope="read"
core/mcp/policy.py                     # scope "read" ⇒ solo tools con mutates=False
core/mcp/views.py                      # pasa el scope a tools/list y tools/call
core/schema*.py                        # query mcpTokens, mutations createMcpToken / revokeMcpToken
core/account_deletion.py, services/data_export.py   # se borra con la cuenta; no se exporta
core/mcp/tests/test_personal_tokens.py # 16 tests (incluye studio sin escrituras, IDOR, revocada → 401)
core/mcp/tests/test_write_tokens.py    # alcance write: solo Studio, 7/30 días, sin delete/kill, sigue al plan, rate limit
frontend: settings/plugins/muse/page.tsx, fila en settings/plugins, graphql/session.ts, messages/{es,en}.json
```

## 1. Qué es Muse y cómo se conecta un tercero

Meta abrió su plataforma de conectores para **Muse** (su asistente de IA) el 18 de septiembre de 2026.
Un desarrollador envía su conector en **platform.muse.ai** (algunas fuentes dicen muse.ai/platform),
Meta lo revisa, y si lo aprueba aparece en la app en **Settings → Connectors**, donde cada usuario
lo conecta con su propia cuenta.

Lo que se sabe del formulario (fuentes de terceros, ver §8):

| Paso | Qué piden |
|---|---|
| Overview | nombre, empresa, web, prompts de ejemplo, ícono 512×512 (PNG/SVG), si acepta pagos, contacto, email de soporte, **URL de política de privacidad y de términos** |
| Technical | tipo: **"Existing MCP"** (endpoint MCP alojado + docs) o **"Raw API"** (URL + OpenAPI opcional); restricciones de acceso (regiones, etc.); auth: **API key / OAuth con PKCE / otro** |
| Review | confirmar derechos sobre la marca; aceptar los *Muse Connector Terms* |

Meta revisa requisitos funcionales, de seguridad y legales con pruebas *end to end*. Hubo más de
2,000 solicitudes la primera semana y se está dando de alta por oleadas: **la revisión tarda
semanas**.

Reglas de producto que reporta una consultora citando las guías de Meta (no confirmadas por
una segunda fuente):
- Cada tool se clasifica como **lectura**, **escritura** o **escritura sensible**. Una tool que lee
  y escribe cuenta como escritura.
- Lecturas y escrituras piden permiso la primera vez ("Always allow"); las sensibles lo piden
  **siempre**.
- Las tools se aprueban **una por una**.
- Meta puede usar las interacciones (consultas, llamadas a tools, resultados) para operar y mejorar
  Muse; el ajuste de entrenamiento de Muse viene **encendido por defecto**.
- Muse está disponible en EE. UU., Canadá y (según una fuente) Singapur.

**Lo que nadie ha publicado:** versión de MCP o transporte que usa Muse, si hace Dynamic Client
Registration, límites de tamaño de respuesta, número de tools o timeouts.

## 2. Recomendación

**Enviar el servidor MCP que ya existe (`/mcp/`) como conector "Existing MCP".** Es la misma
pieza que usa Claude: JSON-RPC sobre HTTP, OAuth 2.1 con PKCE, gating por plan en
`core/mcp/policy.py`, revocación y auditoría. No hay que reescribir tools ni tocar
`core/services/*`.

Igual que con Claude, **la inferencia la paga Meta/el usuario, no nosotros**. El conector solo
cuesta infraestructura (Render + Postgres), que ya protege el rate-limit por plan.

Lanzar con **solo lectura + `set_project_priority`** para todos los planes, y abrir escrituras
(studio/admin) en una segunda solicitud una vez aprobado. Razones: las tools se aprueban una por
una, una lista corta pasa más rápido, y el riesgo de privacidad de mandar datos que Meta puede usar
para entrenar es menor si primero solo se leen.

## 3. Brechas entre lo que tenemos y lo que Muse probablemente pide

| # | Brecha | Hoy | Cambio propuesto |
|---|---|---|---|
| 1 | **Cliente OAuth preregistrado y confidencial** | Solo DCR con clientes públicos (`token_endpoint_auth_method: none`, `core/mcp/oauth/views.py:75`) | Permitir crear un cliente fijo para Muse con `client_secret` (hasheado) y `client_secret_post`/`basic` en `/oauth/token`, manteniendo PKCE. Se registra a mano (comando `manage.py create_oauth_client --name Muse --redirect-uri …`). DCR sigue igual para Claude. |
| 2 | **Clasificación de tools en 3 niveles** | `readOnlyHint` y `destructiveHint` solo en `delete_*` (`core/mcp/adapter.py`) | Añadir al decorador `@tool` un nivel `sensitivity` (`read` / `write` / `sensitive`); marcar como `sensitive` los `delete_*` y los que cambian estado irreversible (p. ej. matar un proyecto al cementerio). El adaptador lo traduce a anotaciones MCP y lo exportamos como tabla para el formulario. |
| 3 | **Política por canal** | Una sola `MCP_TOOL_POLICY` para todos los clientes | Clave por cliente en la policy (`claude`, `muse`), resuelta desde el `client_id` del token. Permite lanzar Muse en solo lectura sin tocar Claude. |
| 4 | **Consentimiento de privacidad** | `ai_consent` cubre llamadas a Anthropic; el conector no pasa por ahí | La pantalla de consentimiento OAuth (`/oauth/consent`) muestra, para Muse, que los datos que lea Muse quedan sujetos a la política de Meta y pueden usarse para mejorar sus modelos. Actualizar la política de privacidad pública y `PRIVACIDAD_CAMBIOS.md`. |
| 5 | **UI en Ajustes** | Página `settings/plugins/claude` | Generalizar a `settings/plugins/[provider]` o añadir `settings/plugins/muse`, reutilizando "Conexiones activas" filtradas por cliente. i18n en `messages/{es,en}.json` (web) y en móvil si se expone ahí. |
| 6 | **Cuenta de prueba para Meta** | — | Cuenta demo en plan studio con datos sembrados (proyectos, tareas, notas) para el QA *end to end* de Meta. |
| 7 | **Tamaño de respuestas** | Truncado heredado del asistente | Revisar que ninguna tool devuelva más de ~10k tokens (Muse no publica límite; usar el de Claude como referencia segura). |

Lo que **no** cambia: `/mcp/`, el scoping por `user_id`, quotas, `core/services/*`, el modelo de
amenazas de `PLAN.md` §9 (el usuario sigue siendo el principal; Muse es otro cliente no confiable).

## 4. Fases

1. **Verificar requisitos (0.5 día).** Crear cuenta en platform.muse.ai, leer las guías y los
   términos de Meta de primera mano, y confirmar: transporte, DCR vs cliente fijo, redirect URI de
   Muse, límites. Ajustar esta propuesta con lo que diga Meta.
2. **Backend (2–3 días).** Brechas 1, 2, 3 y 7, con tests en `core/mcp/tests/` (cliente confidencial,
   secreto inválido, policy por cliente, que Muse no vea escrituras).
3. **Privacidad y UI (1–2 días).** Brechas 4 y 5; actualizar política de privacidad y bitácora.
4. **Envío.** Cuenta demo (brecha 6), ícono, prompts de ejemplo, docs de tools, formulario.
5. **Revisión de Meta (semanas).** Responder a QA. Al aprobarse, encender la página de Ajustes.
6. **Escrituras (después).** Segunda solicitud con las write tools para studio/admin.

## 5. Datos para el formulario (borrador)

- **Nombre:** Continuity
- **Tipo:** Existing MCP — `https://<backend>/mcp/`
- **Auth:** OAuth con PKCE (cliente confidencial preregistrado)
- **Acepta pagos:** No
- **Regiones:** sin restricción
- **Prompts de ejemplo:**
  - "¿Qué tengo pendiente esta semana en Continuity?"
  - "¿En qué proyectos no he avanzado en 10 días?"
  - "Busca mis notas sobre el lanzamiento y resúmelas."
  - "Sube la prioridad del proyecto Web a alta."

## 6. Riesgos

- **Requisitos sin confirmar.** Todo lo de §1 viene de blogs de terceros; la fase 1 existe para eso.
- **Entrenamiento con datos de usuarios.** Por defecto Meta puede usar lo que el conector devuelva.
  Debe quedar explícito en el consentimiento; si no es aceptable, no lanzar.
- **Mercado.** Muse no está en México ni en Latinoamérica por ahora. Si la base de usuarios es
  mayormente hispanohablante fuera de EE. UU., el alcance inmediato es chico.
- **Términos.** Licencia a Meta para usar la marca, responsabilidad de Meta topada en US$1,000, aviso
  de incidentes en 48 h (según la misma consultora). Revisar antes de aceptar.

## 7. Alternativa descartada (por ahora)

Usar el **modelo** de Meta (Meta Model API) en el asistente in-app en lugar de Anthropic. Es otra
cosa: cambiaría quién paga la inferencia (nosotros), exigiría reescribir el loop de tools de
`core/assistant` y no hay spec pública estable. Fuera de alcance de este conector.

## 8. Fuentes

- Stacktree, formulario paso a paso (19–24 sep 2026): https://stacktr.ee/blog/muse-connector-platform
- 9io.ai, guías y términos de Meta citados (24 oct 2026): https://9io.ai/blog/meta-muse-connectors
- Kleio, clases de tools y activación en la app (12 nov 2026): https://www.kleio.ai/article/muse-connector
- Meta, docs de Muse Code (config `mcp_servers`, OAuth 2.1 con DCR en el cliente de código): https://dev.meta.ai/docs/muse-code/extending
- AI Agents Library, MCP en Muse: https://www.aiagentslibrary.com/blog/meta-muse-mcp/
- Páginas de Meta citadas por terceros y **no leídas aún**: https://platform.muse.ai, https://platform.muse.ai/docs, https://platform.muse.ai/terms
