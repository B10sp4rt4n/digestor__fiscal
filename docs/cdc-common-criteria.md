# CDC: criterios comunes, versión 1

CDC reúne las perspectivas Comercial (Cotiza), Fiscal (Digestor Fiscal) e Inteligencia (CIMA). Este documento define el significado compartido de los datos y la aceptación esperada. El contrato ejecutable de esta entrega homologa las observaciones fiscales de lectura; las demás reglas fijan el objetivo y se distinguen de su cobertura actual.

## Responsabilidad y fuente

| Ángulo | Autoridad sobre el hecho | Evidencia y límite |
| --- | --- | --- |
| Cotiza · Comercial | Oportunidad, cotización, revisión de propuesta y resultado comercial | Una propuesta ganada acredita el resultado registrado; facturación y pago conservan sus propios estados. |
| Digestor Fiscal · Fiscal | Documento, respuesta de timbrado, acto de cancelación, sustitución y REP | Estado interno, respuesta PAC y observación SAT conservan fuente y fecha distintas. |
| CIMA · Inteligencia | Modelo analítico, conciliación, indicadores e incidencias | Cada cifra requiere datos suficientes, base de importe, moneda y procedencia. |
| CDC · Transversal | Correspondencias verificadas y recorrido entre aplicaciones | La navegación conserva identidad de operación y alcance; cada servicio vuelve a comprobar acceso. |

## Criterios acordados

| ID | Criterio común | Aceptación |
| --- | --- | --- |
| CDC-01 | Cuenta = persona; membresía = relación persona–empresa; contratación = módulos habilitados; permiso = acción autorizada. | Tener cuenta o ser administrador local no habilita otras empresas ni módulos. |
| CDC-02 | Los IDs locales se relacionan mediante un mapa explícito, verificado y revocable. | Una coincidencia de correo, nombre o RFC no crea vínculos durante una solicitud. |
| CDC-03 | El acceso efectivo intersecta identidad, sesión, usuario, membresía, empresa, módulo, delegación cuando aplique, permiso local y recurso. | Revocar uno de los requisitos deniega la siguiente solicitud protegida. La interfaz no sustituye el control del servidor. |
| CDC-04 | Administración de empresa tiene alcance local. El contexto global requiere selección explícita y auditoría. | Un administrador de SynAppsSys sólo recibe usuarios y recursos de SynAppsSys en ese contexto. |
| CDC-05 | La operación conserva vínculos exactos a oportunidad, propuesta, revisión, borrador y UUID. | Los enlaces faltantes quedan sin vincular. Nombre e importe sólo sugieren candidatos. |
| CDC-06 | Propuestas, documentos y pagos admiten relaciones múltiples. | No se suman opciones comerciales como ventas adicionales ni se fuerza una relación 1:1 general. |
| CDC-07 | Importe comercial, neto antes de impuestos, impuestos, total fiscal, pago documentado, pago bancario y saldo son conceptos separados. | Comparar exige misma empresa, documento, moneda y base. La tolerancia del total en el piloto es 0.01 en moneda original. |
| CDC-08 | Cada conversión declara tasa, fuente, fecha y dirección. | Las monedas se presentan separadas si falta información de conversión. |
| CDC-09 | Estado comercial, timbrado, solicitud de cancelación, observación fiscal y cobro son dimensiones independientes. | Timbrado conserva su significado aun cuando se observa una cancelación. |
| CDC-10 | La ausencia de observación no acredita vigencia ni contradice por sí sola una cancelación observada. | Sólo observaciones conocidas opuestas de vigencia/cancelación disparan revisión por este criterio. |
| CDC-11 | Cancelaciones, sustituciones y correcciones preservan el original y sus relaciones. | El documento cancelado permanece en historial y se separa de importes operativos bajo la política correspondiente. |
| CDC-12 | PUE/PPD y REP son hechos documentales, separados de la conciliación bancaria. | Faltar REP no demuestra deuda; calcular cartera requiere evidencia suficiente de pagos y saldos. |
| CDC-13 | Fecha del hecho, captura y lectura tienen significados distintos. | Actualizar CIMA no actualiza automáticamente un corte de Digestor ni equivale a una consulta nueva al SAT. |
| CDC-14 | Reimportar la misma identidad y contenido no duplica el hecho; contenido distinto con igual identidad requiere revisión. | Una corrección agrega historia. Acreditar transporte requiere entrega y acuse del receptor. |

## Observaciones fiscales implementadas

El normalizador acepta valores fuente y devuelve `active`, `cancelled`, `not_located`, `unavailable` o `unknown`. Conserva el texto original en los registros de origen. Estados como `stamped`, `requested`, `processing`, `rejected` y `not_requested` no acreditan vigencia fiscal actual.

La conciliación de lectura conserva una cancelación observada en cualquier fuente del mismo UUID y empresa. Si también existe observación de vigencia, indica revisión de fuentes y fechas. No elige una fuente como estado SAT actual y no altera el documento, los actos fiscales ni sus bloqueos. `not_located` y `unavailable` siguen siendo situaciones distintas; ambas se conservan en su fuente aunque la síntesis priorice una observación conocida.

| Situación | Lectura común |
| --- | --- |
| Digestor sin registro; CIMA observa cancelación | Cancelación observada; la ausencia no genera contradicción. |
| Digestor observa cancelación; CIMA registra vigencia | Cancelación observada y revisión de fuentes/fechas. |
| XML local vigente; metadatos observan cancelación | Se conservan ambos; revisión de fuentes/fechas. |
| Solicitud aceptada o en proceso | Sin cancelación acreditada por ese estado interno. |
| Consulta sin respuesta | Consulta no disponible. |
| Documento no localizado en la consulta | No localizado; no se convierte en cancelado. |

## Mapeo implementado y cobertura pendiente

| Área | Cobertura de esta entrega | Pendiente para cobertura general |
| --- | --- | --- |
| Contrato | Misma versión y mismos casos sintéticos en los tres repositorios. | Verificación automática conjunta de versiones entre repositorios al publicar. |
| CIMA | `utils/suite_trace.py` consume el criterio común y el Centro de la suite muestra la síntesis junto al estado registrado. | Extender el contrato a los demás modelos analíticos según sus fuentes. |
| Cotiza / CDC | El conciliador del portal consume el mismo criterio y conserva referencias, ámbitos y controles existentes. | Extender el contrato fuera del piloto de consulta cuando se amplíe el alcance. |
| Digestor Fiscal | Las respuestas de lectura de cancelación agregan `cdc_fiscal_observation`; `status` conserva su valor y contrato anterior. | Ampliar el sobre común de hechos a documentos, REP y sustituciones. |
| Empresa y permisos | Se documenta un criterio único; se mantienen los controles actuales y las pruebas de ámbito del piloto. | Inventariar equivalencias por acción, habilitación de módulos y aceptación de cada endpoint administrativo. Esta entrega no acredita que todos los endpoints ya cumplan CDC-01 a CDC-04. |
| Importes y referencias | Se fija una base común; se mantienen comparación decimal y enlaces exactos del piloto. | Sobre con revisión comercial explícita, relaciones múltiples generales y conciliación completa por base de importe. |

## Archivos y validación

Contrato: `config/cdc_criteria.json` en CIMA y Digestor; `cotiza-web/lib/suite/criteria.json` en Cotiza. Casos compartidos: `tests/fixtures/cdc_criteria_cases.json` en los tres repositorios. Los normalizadores son de lectura y requieren que el llamador filtre empresa y UUID antes de invocarlos.

Los mismos 15 escenarios se ejecutan en los tres adaptadores: ausencia, timbrado, vigencia, cancelación en una sola fuente, solicitud pendiente, fuentes opuestas, formato, consulta no disponible y documento no localizado. En CIMA y Cotiza también pasan por el conciliador real. Digestor comprueba que el campo derivado conserva el estado interno y no cambia la representación de pagos.

Esta entrega se prepara en las ramas CDC existentes. Su integración y publicación se reportan por separado; la presencia de los archivos no acredita despliegue, sincronización automática, sesión única ni autorización central.
