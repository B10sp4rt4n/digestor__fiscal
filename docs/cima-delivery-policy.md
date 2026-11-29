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

Las cancelaciones confirmadas agregan evidencia sin reemplazar el original.
Las sustituciones son UUID distintos con relaciones 04; no implican por sí
mismas la cancelación del anterior. La acreditación bancaria es independiente.

Pruebas locales de política/outbox: tests/test_cima_policy.py (SQLite).
No equivalen a pruebas PostgreSQL de concurrencia y rollback del receptor.
El contrato, matriz completa y bloqueos de activación se documentan en CIMA,
docs/digestor-delivery-v2.md. Incluyen confirmar la vinculación durable de Cotiza,
recuperación tras fallo del journal posterior al PAC y consumidores de saldos.
Esta propuesta no debe activarse antes de resolver esos bloqueos y probar
el modo sombra. El piloto v1 debe quedar sin pendientes antes del cambio de modo.
