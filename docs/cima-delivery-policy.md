# Entrega futura por política — propuesta sin activar

La capacidad CIMA_DELIVERY_POLICY_ENABLED permanece false. Si se habilita,
CIMA_DELIVERY_POLICY_SHADOW permanece true hasta una activación separada.
La migración cima_delivery_policy.sql es aditiva y no crea políticas habilitadas.
No se aplicó a bases externas ni productivas; las pruebas usan bases desechables.

El origen comercial estructurado se registra solo para la empresa y cuenta
emisora configuradas en una política vigente. Cotiza aporta tenant, propuesta
y huella de partidas/moneda desde su contexto del servidor. Los futuros
timbrados confirmados/recuperados conservan una intención de entrega dentro de
su auditoría fiscal inmutable y en la misma transacción que su XML. La preparación
del evento de transporte se ejecuta después del commit. No utiliza listas de
borradores. El journal se pagina y los acuses mantienen su identidad persistente.

La migración adicional cima_delivery_bindings.sql prepara claves de creación
y confirmaciones persistentes; tampoco se aplicó. Digestor serializa solicitudes
idénticas por empresa y hash del cuerpo, y devuelve el borrador ya creado si
su contenido sigue intacto y no está emitido ni en proceso. Un cambio de datos
es otra solicitud; no se sobrescribe el borrador previo. La numeración gestionada
se excluye de la huella comercial porque se asigna después de la reserva.

POST /v1/billing/drafts/{id}/commercial-origin/confirm recibe event_id,
event_sha256 y event_payload del evento guardado en Cotiza. Revalida JWT, cuenta
emisora local activa, política, empresa, propuesta, revisión y RFC. Conserva
la evidencia y devuelve el mismo acuse al repetirla. El timbrado de un borrador
v2 exige confirmación y contenido comercial sin cambios, también tras tomar
la reserva de fila. Un origen sin confirmar no entra al journal. El payload v2
incluye commercial_binding para que CIMA verifique y conserve la misma evidencia.

Esta confirmación acredita lo declarado por el servicio autorizado sobre su
lectura del guardado local; no es firma digital ni consulta directa a la base
Cotiza desde Digestor. No implica pago o validación bancaria.

Las cancelaciones confirmadas agregan evidencia sin reemplazar el original.
Las sustituciones son UUID distintos con relaciones 04; no implican por sí
mismas la cancelación del anterior. La acreditación bancaria es independiente.

## Recuperación posterior a la confirmación fiscal

La migración cima_delivery_recovery.sql es aditiva e inactiva; no fue aplicada
a servicios externos. Prepara seguimiento, cursores e historial de intentos.
La intención original vive en la auditoría fiscal existente, no en estas tablas
de seguimiento, y conserva XML, hash, referencia y ambiente observado antes
de llamar al proveedor. REP, sustituciones y cancelaciones usan el mismo patrón.

El poll autorizado descubre auditorías ya confirmadas por empresa, en páginas
acotadas y con vuelta al inicio para encontrar commits tardíos. Verifica la
cadena de hashes, identidad del sujeto, resultado fiscal y contenido antes de
materializar. Nunca llama al PAC, SAT ni banco, ni modifica estados fiscales.
Si falta la evidencia de ambiente de la solicitud original, no lo infiere de
la configuración actual ni exporta automáticamente el documento.

Cada materialización usa un savepoint y conserva un historial de intentos. Un
fallo SQL del journal deja intactos el XML y la confirmación fiscal ya guardados;
los demás documentos pueden avanzar. Hay cinco intentos automáticos con espera
creciente. El estado materialized significa evento listo en el journal, no
recepción en CIMA ni cobro bancario. El acuse de CIMA sigue siendo independiente.

POST /v1/billing/delivery-recovery/{audit_kind}/{audit_id}/retry permite a la
cuenta emisora autorizada volver a poner en cola un caso por revisar, después
de revalidar usuario, política, empresa y auditoría. No borra intentos anteriores
ni permite sustituir evidencia alterada. No ejecuta ninguna operación fiscal.

El fallo de la propia transacción fiscal es otro caso: sin commit no se afirma
un resultado local confirmado ni una entrega pendiente recuperable. La reserva
original permanece protegida; no se vuelve a timbrar automáticamente. Este
caso requiere la conciliación fiscal específica del resultado incierto.

Pruebas locales de política/outbox: tests/test_cima_policy.py (SQLite).
No equivalen a pruebas PostgreSQL de concurrencia y rollback del receptor.
El contrato, matriz completa y bloqueos de activación se documentan en CIMA,
docs/digestor-delivery-v2.md. La vinculación durable ya tiene implementación y
pruebas nativas; la recuperación del journal también pasó con fallos controlados.
La validación conjunta final usó PostgreSQL 16.2: 191 pruebas del flujo, 26 de
REP/SAT y 34 de Cotiza aprobadas, sin omitidas. Incluye continuidad de una misma
referencia y evidencia a través de los tres módulos, con PAC sintético.
Ver en CIMA docs/cdc-native-postgres-validation.md para límites y versiones.
Queda revisar consumidores de saldos no cubiertos, PostgreSQL 17/CI v2 y modo
sombra antes de activar. Casos de vinculación en
tests/test_cima_binding.py, tests/test_cima_binding_creation.py y
tests/test_cima_binding_postgres.py; estos últimos exigen PostgreSQL desechable.
Las pruebas de recuperación están en tests/test_cima_delivery_recovery.py y
tests/test_cima_recovery_postgres.py; las últimas requieren PostgreSQL nativo.
Esta propuesta no debe activarse antes de resolver esos bloqueos y probar
el modo sombra. El piloto v1 debe quedar sin pendientes antes del cambio de modo.

## Evaluación en sombra de sólo lectura

Con POLICY_SHADOW=true, poll devuelve events=[] y candidates paginados del
journal capturado: identidad y hash del evento, UUID, tipo, acción documental o
cancelación, elegibilidad y motivos. No expone XML ni el texto de evidencia
comercial. Una coincidencia con política/mapeo actuales es candidata; un acuse
existente o un cambio de destino, versión o tenant Cotiza la excluye.

Esta ruta no ejecuta drain/discover, no materializa, no confirma transacciones,
no modifica cursores ni crea acuses. recovery_states sólo agrega el seguimiento
ya existente por empresa. scope declara explícitamente que las auditorías aún
no procesadas NO se han evaluado: cero candidatos no demuestra cero pendientes
fiscales. La recuperación activa continúa exclusivamente en la ruta no sombra.
La captura previa del journal y la simulación de auditorías pendientes requieren
una evaluación independiente; no se activa ningún servicio para obtenerla.

Verificación incremental: 21 pruebas locales de política/autorización aprobadas,
incluidas consulta SQLite query_only, prohibición de commit/drain, exclusión por
acuse/mapeo, paginación y aislamiento. No es evidencia de ejecución productiva.

Revisión estática de consumidor CIMA V2: rama feat/cima-v2-selfhost, commit
0804917db1dfb54e4029ddb01acf2401d5283d1b. read_suite usa transacción readonly
para analytics y resuelve membresía administrativa activa del servidor.
utils/cima_operational_data.py llama a payment_coverage.build_rows y comparte
utils/payment_source.py para REP canónicos y legados, con alcance por empresa
y estado fiscal. La interfaz operational-data.ts conserva saldos desconocidos
como null, separa monedas y reporta cuántas facturas no son evaluables.
No se modificó esa rama ni se afirma una prueba HTTP/navegador de V2.

## Auditorías todavía no descubiertas: sombra fiscal

POST /v1/cima/deliveries/shadow-audits recibe audit_kind (invoice, rep,
revision o cancellation), after (ID opaco) y limit (1 a 25). La cuenta lectora
sigue restringida a su empresa y se revalida como usuario local activo. No se
habilitó el endpoint en ningún servicio. En PostgreSQL el handler inicia una
transacción REPEATABLE READ READ ONLY; rechaza una transacción ya abierta con
escritura. El cierre de sesión la revierte, sin commit ni bloqueo FOR SHARE.

Lee una página de todas las auditorías de esa fuente, no sólo de las filas
registradas en recovery. Verifica la cadena hasta cada acto, el resultado fiscal,
el ambiente original, los hashes del XML, el origen/vinculación comercial y la
política actual. Comparte materialize(preview=True) y los constructores de payload
con la ruta real. Los constructores en preview no escriben journal ni excepciones.
El ID y hash predichos se comparan con los generados posteriormente en pruebas.

| Estado | Interpretación |
|---|---|
| eligible | Acto confirmado y evidencia verificable; se prepararía un evento nuevo |
| prepared | Evento idéntico ya guardado; todavía sin acuse persistido |
| acknowledged | Evento idéntico con acuse guardado en origen; no es una consulta nueva a CIMA |
| review | Falta vínculo/original, ambiente no acreditado, cambio de mapeo, conflicto de hashes o evidencia no verificable |
| excluded | Acto no final, sin intención fiscal válida, capacidad inactiva o documento no productivo |

La respuesta muestra motivo, identidad/hash del acto y, cuando la validación
permite construirlo, propuesta, UUID, identidad/hash del evento y relaciones 04.
No devuelve XML ni evidencia comercial en bruto. Una sustitución no cancela al
original. La cancelación necesita el documento original ya capturado: sombra
no lo incorpora implícitamente. Un fallo SQL interrumpe la evaluación; no se
convierte en un resultado vacío exitoso.

Cada fuente tiene paginación independiente, next_cursor y has_more. Una tabla
faltante declara source_unavailable (cobertura desconocida). Completar una página
no demuestra que no haya pendientes en otras fuentes, ni registros futuros. Se
debe reiniciar una pasada para detectar commits tardíos anteriores al cursor.
Los actos legados sin intención quedan excluidos explícitamente; su recuperación
no se autoriza ni se infiere usando el ambiente configurado hoy.

La ejecución conjunta ampliada aprobó 219 pruebas del flujo y 26 REP/SAT, sin
fallidas ni omitidas, en PostgreSQL 16.2. Incluye el endpoint en transacción nativa
de sólo lectura y coincidencia del evento predicho con el materializado después.
La proyección operativa V2 se comprobó con sus SQL y fuente fijada por manifiesto;
34 pruebas propias del consumidor V2 pasaron aparte. No son pruebas de navegador,
SAT, PAC o banco reales. Evidencia y límites completos en CIMA:
docs/cdc-native-postgres-validation.md. No se habilitó ninguna política/servicio.
