# Entrega futura por política — propuesta sin activar

La capacidad CIMA_DELIVERY_POLICY_ENABLED permanece false. Si se habilita,
CIMA_DELIVERY_POLICY_SHADOW permanece true hasta una activación separada.
La migración cima_delivery_policy.sql es aditiva y no crea políticas habilitadas.
No se aplicó a ninguna base en este trabajo.

El origen comercial estructurado se registra solo para la empresa y cuenta
emisora configuradas en una política vigente. Cotiza aporta tenant, propuesta
y huella de partidas/moneda desde su contexto del servidor. Los futuros
timbrados confirmados/recuperados registran XML y evento dentro de la misma
transacción fiscal; no utilizan listas de borradores. El journal se pagina y
los acuses siguen usando la identidad persistente del evento.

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

Pruebas locales de política/outbox: tests/test_cima_policy.py (SQLite).
No equivalen a pruebas PostgreSQL de concurrencia y rollback del receptor.
El contrato, matriz completa y bloqueos de activación se documentan en CIMA,
docs/digestor-delivery-v2.md. La vinculación durable ya tiene implementación y
pruebas locales; falta validación PostgreSQL conjunta, recuperación tras fallo
del journal posterior al PAC y consumidores de saldos. Casos nuevos en
tests/test_cima_binding.py, tests/test_cima_binding_creation.py y
tests/test_cima_binding_postgres.py; estos últimos exigen PostgreSQL desechable.
Esta propuesta no debe activarse antes de resolver esos bloqueos y probar
el modo sombra. El piloto v1 debe quedar sin pendientes antes del cambio de modo.
