# Entrega piloto a CIMA

Esta entrega agrega un transporte de lectura optativo, deshabilitado por defecto. CIMA consulta por HTTPS el XML original de facturas y REP dentro de una lista explícita de hasta 50 borradores. No ejecuta timbrados, cancelaciones, solicitudes SAT ni cambios a cobros.

## Contrato

`POST /v1/cima/deliveries/poll` exige JWT del único usuario de servicio configurado, rol local `viewer`, empresa origen exacta y usuario activo al consultar. Ese usuario queda restringido a estos endpoints. Se comprueban RFC emisor, UUID, tipo I/P y hash del XML. El RFC no crea equivalencias de empresas: el destino y la lista de borradores se configuran explícitamente.

Cada contenido genera un evento estable `cdc-cfdi/1`, almacenado antes de responder. Poll devuelve hasta cinco eventos pendientes, con un máximo total de 7 MB. Un cambio de observación de cancelación genera otro evento y conserva el anterior. La observación requiere empresa, UUID y hash exactos; también se admite el historial inmutable del piloto original, previa verificación de su cadena. El transporte no realiza una consulta SAT nueva.

`POST /v1/cima/deliveries/ack` conserva el acuse del receptor y su fecha. Repetir el mismo acuse es seguro; un acuse diferente para el mismo evento se rechaza. CIMA confirma después de guardar documento y acuse en una misma transacción.

## Activación separada

Primero aplicar la migración revisada `migrations/cima_delivery_events.sql`. Después crear un usuario dedicado con contraseña aleatoria y rol `viewer`, perteneciente sólo a la empresa origen verificada. No usar la cuenta de una persona ni la cuenta operadora de Cotiza.

Configurar `CIMA_DELIVERY_USERNAME`, `CIMA_DELIVERY_COMPANY_ID`, `CIMA_DELIVERY_EMITTER_RFC`, `CIMA_DELIVERY_TARGET_COMPANY_ID` y `CIMA_DELIVERY_DRAFT_IDS` (JSON con los IDs revisados). Finalmente habilitar `CIMA_DELIVERY_ENABLED=true`. El trabajador genérico de salida no participa.

Revocar el usuario bloquea el siguiente poll/ack aun si el JWT no ha vencido. Deshabilitar la capacidad detiene nuevas entregas y conserva eventos y acuses. Reducir la lista excluye sus eventos pendientes. Los documentos históricos de laboratorio fuera de la lista permanecen excluidos.

La prueba conjunta de productor y receptor se mantiene en CIMA y fija el commit exacto de este productor. Usa PostgreSQL desechable y datos sintéticos. Una activación real requiere verificar ambos extremos; las pruebas locales no la acreditan.
