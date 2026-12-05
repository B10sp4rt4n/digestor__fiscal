# Hora fiscal en México

`Comprobante.Fecha` se calcula desde UTC en la hora civil del CP de
`LugarExpedicion`. `FechaTimbrado` lo devuelve el PAC y nunca se recalcula ni
se modifica el XML firmado. Facturas, sustituciones, REP y los XML de prueba
usan la misma conversión. El desplazamiento global
`TIMBRACFDI_EMIT_OFFSET_HOURS` deja de intervenir en el XML generado.
La consulta de RFC que prepara un CFDI sintético sólo puede contactar al PAC
cuando tanto el entorno como el destino corresponden al sandbox identificado;
en producción informa que la comprobación no está disponible.

La instantánea `app/data/fiscal_timezones_mx.json` cruza:

* El catálogo c_CodigoPostal de CFDI 4.0, obtenido del espejo
  `phpcfdi/resources-sat-catalogs`, commit
  `573212f20e2f2c7eda4c953cdf5171886cc9e7cf` (4 de diciembre de 2026).
* Los municipios SEPOMEX del espejo `gomflo/codigos-postales-mexico`,
  instantánea del 30 de noviembre de 2026: Chihuahua blob
  `3cbd9c81cea45dc5de4c31117d19d8074be3ba61`, Coahuila
  `ee5eb4a6e2392d654e9aff013b66f339886c3e2d`, Nuevo León
  `80ef667a31ff69ae8bca3c5995b59507e23dd899`, Tamaulipas
  `ba5636400408832d25a2e12cc5bbc9394b36ea88`, Nayarit
  `c337d0c9126a1628f9955b17444cec752fdaae37`.
* Artículos 3 y 5 de la [Ley de los Husos Horarios](https://www.diputados.gob.mx/LeyesBiblio/pdf_mov/Ley_de_los_Husos_Horarios_en_los_Estados_Unidos_Mexicanos.pdf)
  y datos IANA fijados en `tzdata==2026.6`.

Los espejos son fuentes secundarias: esta instantánea no afirma ser una copia
descargada directamente del SAT. El catálogo refleja 93,906 claves para las
que se pudo seleccionar una zona; omite 1,842 claves de Chihuahua sin
municipio contrastable. Por ejemplo, algunos códigos postales de oficinas
postales no aparecen en el espejo de asentamientos. Un CP omitido o desconocido
no permite reservar ni enviar el timbrado; debe incorporarse únicamente tras
verificar su ubicación en una fuente autorizada. La copia de c_CodigoPostal
contiene discrepancias con la ley vigente para municipios de Chihuahua: la
zona legal se calcula con el municipio corroborado, no copiando sus offsets.
La aceptación del PAC para esas discrepancias requiere una prueba controlada;
ninguna prueba de este cambio contacta al PAC.

Una sustitución ya preparada se contrasta con el instante UTC de su acto de
preparación antes de reservarla. Si la hora del XML no corresponde al CP,
debe descartarse y prepararse de nuevo; no se reescribe la evidencia ni se
envía al PAC. Los complementos no enviados o rechazados generan un nuevo XML
preliminar con la zona correcta; los resultados inciertos conservan su XML.

Para fechas antiguas anteriores a 2023 o instantes locales inexistentes o
repetidos durante el cambio de horario, se exige revisión antes de registrar
un pago nuevo. Las declaraciones e historiales existentes conservan sus
bytes, hashes y el criterio anterior; la verificación reconoce ese criterio
para mantener acceso. El REP interpreta el instante del pago en la zona del
lugar de expedición; si el pago se recibió en otra ubicación, debe revisarse
ese dato antes de timbrar. Esto no identifica por sí solo el lugar efectivo de
recepción del pago.

Las actualizaciones de la ley, de `tzdata` o de los catálogos SAT/SEPOMEX
requieren regenerar la instantánea, cotejar cambios y pruebas por zona y por
transición, y revisar los CP omitidos. No se debe sustituir una zona dudosa
por un offset genérico ni usar la zona del navegador o del servidor.

El generador sin red `scripts/build_fiscal_timezones.py` verifica los hashes Git
de los archivos de entrada fijados y genera una salida determinista. Ejecutar
`python scripts/build_fiscal_timezones.py --sat-dir DIR_SAT --sep-dir DIR_SEP --output SALIDA`
y comparar la salida con la instantánea; para actualizar fuentes, revisar
primero y cambiar expresamente los identificadores y las reglas aplicables.
