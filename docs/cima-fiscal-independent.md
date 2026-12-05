# Entrega fiscal sin origen comercial

La autorización fiscal y la asociación comercial tienen alcances distintos.
Un CFDI de producción emitido por la empresa habilitada puede llegar a CIMA
aunque no exista una propuesta vinculada; el evento no afirma que esa relación
exista. Cuando la relación comercial esté confirmada se conserva el contrato
`cdc-cfdi/2` y su evidencia habitual.

Con `CIMA_DELIVERY_FISCAL_ONLY_ENABLED=true`, la recuperación emite
`cdc-cfdi/3` para actos fiscales verificables cuyo origen o confirmación comercial
no existe. Esta capacidad está desactivada por defecto y requiere la política
vigente de empresa, emisor y destino. La recuperación verifica la cadena del
acto, el ambiente productivo, el XML y sus huellas antes de crear el evento.
La referencia al acto de Digestor no constituye una consulta independiente al
SAT. No se cambia el emisor, el XML, el UUID ni se solicita otro timbre.

El canal del SAT sigue teniendo su propio corte y cubre documentos emitidos por
otros medios. CIMA conserva una sola venta por UUID y mantiene observaciones de
cancelación y relaciones de sustitución. Un evento fiscal y uno comercial pueden
referirse al mismo UUID sin duplicar la factura; sus evidencias se conservan por
separado.

Secuencia: publicar primero el receptor de CIMA compatible con `cdc-cfdi/3` en
los trabajadores de Digestor y SAT, verificar su salud, publicar Digestor con la
opción desactivada, y habilitarla solo para el servicio con la política existente.
Los eventos que ya agotaron reintentos requieren reencolado autorizado después
de validar su acto. Las claves históricas y demás motivos de revisión no se
reencolan indiscriminadamente. La opción se puede apagar para detener nuevas
entregas fiscales sin modificar las facturas ya recibidas.
