<!-- markdownlint-disable-file -->
# Decide Inclusion — Apolo Educativo (Interfaz Infantil Neurodivergente)

* **Project:** `apolo-educativo`
* **Subject:** `interfaz-infantil-neurodivergente`
* **Mode:** `decide-inclusion`
* **Status:** Current
* **Source references:**
  * Rúbrica docente del curso y directriz explícita de la profesora (`apolo_educativo_olas_plan.md`)
  * Auditoría visual y de contraste ejecutada en vivo sobre `https://apolo-educativo.vercel.app/` (`public/index.html`, `public/estilos.css`, `public/app.js`)
  * W3C Cognitive and Learning Disabilities Accessibility Task Force (`W3C COGA`: *Making Content Usable for People with Cognitive and Learning Disabilities*, W3C Working Group Note — citado por identificador)
  * GOV.UK Design System (*One thing per page* / claridad tipográfica, Open Government Licence v3.0)

## Observed

* En la versión inicial desplegada (`https://apolo-educativo.vercel.app/`), cuando el sistema operativo está en esquema oscuro (`prefers-color-scheme: dark`), la página abre directamente en modo oscuro y presenta fallos severos de contraste `1.13:1` (`#2e1d00` sobre `#2e2a1e`) en `.reto-etiqueta` y `.paso-punto.completado`.
* El indicador de estado `#estado-pensando` selecciona por error `span:last-child` (que coincide con el tercer punto de `.puntos-calma` de `0.6rem × 0.6rem`), provocando que el texto *"Apolo está pensando tu siguiente pista…"* se desborde una palabra por línea encima del avatar y la burbuja de mensaje.
* En el diálogo **Modo Profe / Familia**, `.campo-texto { min-inline-size: 12rem }` desborda la columna de `6.5rem` de `#guia-icono` y se superpone `76px`–`89px` sobre `#guia-ambito`; además, las opciones del `<select id="guia-ambito">` (`matematicas`, `ciencias`, `emociones`, `vida_diaria`) no coinciden con los ámbitos permitidos por el servidor (`comprension`, `ciencias_glosario`, `organizacion`, `creatividad`, `salud_habitos`).
* La pantalla de misión muestra simultáneamente más de 12 controles con bordes de `2px–3px` y emojis decorativos repetidos (cabecera de 6 elementos, barra de pestañas, botón reiniciar, barra de pasos, 2 botones de audio, opciones rápidas, 4 botones sugeridos, micrófono, acordeón de teclado y acordeón de historial), elevando la densidad visual.
* Las tarjetas de `"Elegir guía"` imprimen identificadores internos crudos con guion bajo (`ciencias_glosario`, `salud_habitos`).

## Reported

* El estudiante propietario del proyecto reportó que la interfaz se percibe recargada (*"IA slop"*), con colores extraños, textos oscuros poco legibles y textos que se superponen entre sí, y preguntó directamente si la interfaz está realmente adaptada para niños con neurodivergencia.

## Assumed

* **Assumed:** Mostrar una sola acción primaria clara por turno (hablar o confirmar paso) y agrupar herramientas secundarias reduce la fatiga de decisión y la distracción visual durante una guía escolar de 3 a 5 pasos. Es plausible conforme a los objetivos de enfoque y carga cognitiva de W3C COGA; se validará mediante pruebas de recorrido visual y pruebas reales con usuarios.
* **Assumed:** Iniciar por defecto en un tema diurno de papel cálido suave (en lugar de forzar fondo oscuro por defecto del navegador) con opción explícita de cambio inmediato a modo nocturno calmado mejora la legibilidad inicial y evita deslumbramiento extremo (`#FFFFFF` puro sobre `#000000`). Se validará verificando ratios WCAG AA (`>= 4.5:1`) en ambos temas.
* **Assumed:** Reemplazar etiquetas técnicas (`ciencias_glosario`, `ALL CAPS`, jerga de sistema) por verbos directos y lenguaje literal sin metáforas facilita la comprensión lectora temprana. Se validará revisando el inventario completo de cadenas con `better-writing`.

## Unresolved

* No se han realizado aún sesiones observadas de co-diseño o pruebas de usabilidad presenciales con niños neurodivergentes ni con docentes de educación diferencial usando el prototipo en aula o casa.
* Falta validar en campo si la velocidad por defecto de síntesis de voz (`0.92`) requiere un selector simple de velocidad (`Normal` / `Lento`) directamente junto al botón de escuchar.

## Inclusion Decisions

| Decision area | Current decision | Who may be excluded | Basis and source | Alternative or mitigation | Status |
|---|---|---|---|---|---|
| Memory and attention | Mostrar **una sola tarjeta limpia de paso activo** sin historial ni catálogos compitiendo en pantalla; barra visual lineal de progreso (`Paso 1 de 4`) siempre visible y sin temporizadores ni cuentas regresivas. | Unknown | Observed (densidad de 12+ controles simultáneos en auditoría de `public/index.html`) + Assumed (alineado con W3C COGA sobre foco y memoria de trabajo). | Mantener la conversación previa y el teclado opcional colapsados fuera del foco visual principal, y conservar estrellas al reiniciar o equivocarse. | decided |
| Language and comprehension | Lenguaje literal, cálido y directo en español (`<= 45` palabras por paso), sin `ALL CAPS`, sin slugs internos (`ciencias_glosario` -> `Ciencias y naturaleza`) y con verbos claros al inicio de cada botón. | Unknown | Observed (slugs crudos y `text-transform: uppercase` en `public/estilos.css:764`) + Reported (rúbrica docente: 1 sola idea corta, tolerancia a errores de tipeo/pronunciación). | Combinar cada instrucción escrita con lectura en voz alta (`Escuchar`) y un recuadro limpio de apoyo visual (`Ejemplo visual`). | decided |
| Sensory assumptions | Tema predeterminado **Papel Día** de contraste suave y legible (`#F7F6F2` + tarjetas blancas limpias + azul amable `#2563EB` + verde logro `#15803D` + ámbar estrella `#D97706`), sin destellos, sin bordes pesados en cada caja y con cambio en 1 clic a **Modo Noche Suave** con contraste verificado `>= 7:1` y soporte `prefers-reduced-motion`. | Unknown | Observed (fallo `1.13:1` en modo oscuro en `.reto-etiqueta` y `.paso-punto.completado`, y lag de repintado con `:has(meta)`) + Reported (colores raros y textos oscuros). | Permitir desactivar lectura automática de voz en 1 toque (`Voz automática`), escalar letra (`Letra grande`) sin romper ni superponer columnas, y usar `data-tema` directo en `<html>`. | decided |
| Motor and interaction assumptions | Interacción completa **cero teclado**: áreas táctiles amplias (`>= 52px`–`68px`), separación `>= 12px` entre botones, `touch-action: manipulation`, micrófono grande de 1 toque para empezar/enviar y botones de respuesta rápida en rejilla ordenada de 2 columnas iguales. | Unknown | Reported (rúbrica docente: cero manual, botones grandes debajo de cada mensaje, sin tocar teclado) + Observed (botones huérfanos de distinta altura en rejilla de 3 columnas). | Ofrecer siempre triple vía equivalente para avanzar: voz (`Hablar`), botones grandes táctiles y teclado plegable opcional con navegación completa por `Tab`/`Enter`/`Escape`. | decided |
| Environmental and situational demands | Operación silenciosa o hablada adaptable (en aula ruidosa sin micrófono funciona 100% con botones táctiles; en casa o con fatiga lectora funciona con voz y audio), tanto en navegador móvil/PC como dentro de Telegram. | Unknown | Reported (rúbrica docente: canales duales PWA en Vercel + Telegram, enlaces compartibles en redes `?guia=...`). | Si el micrófono falla o hay silencio/ruido ambiente, responder sin mensajes de error alarmistas ofreciendo los botones del paso actual. | decided |

## Research Coverage

* People with relevant access needs included: None known (diseño fundamentado en la rúbrica pedagógica del curso, auditoría técnica de accesibilidad y guías W3C COGA, sin sesiones empíricas registradas con participantes aún).
* Coverage gaps: Falta validación directa con niños con TDAH, TEA y dislexia y con sus docentes/familias en dispositivos móviles reales.
* Participant accommodations or co-design needs: Sesiones cortas (10–15 min), sin presión de tiempo, con acompañamiento familiar/docente y elección libre entre voz o botones táctiles (Unresolved).

## Technical Accessibility Handoff

* Conformance questions for `accessibility`:
  * Garantizar contraste `>= 4.5:1` (WCAG 1.4.3 AA) en absolutamente todos los estados claros y oscuros, incluyendo `.reto-etiqueta`, `.paso-punto.completado`, placeholders y botones ocupados/deshabilitados.
  * Corregir desbordamiento y superposición en `.estado-pensando` y `.fila-dos-columnas` a `320px` de ancho y con zoom/letra grande al `200%` (WCAG 1.4.4 y 1.4.10).
  * Añadir `scroll-padding-block-start` en `<html>` para que la cabecera fija nunca cubra el elemento enfocado con teclado (WCAG 2.4.11).
* Surface-specific meaning that may need a Design Intent Record: El botón principal de avance (`Ya hice este paso`) se distingue visualmente y por posición fija (primera acción) de los botones de apoyo (`Dame otra pista`, `Ver ejemplo visual`), manteniendo la misma estructura predecible en todos los pasos.

## Human Review

> **Caution:** AI-generated UX artifacts can sound complete while missing lived experience, contextual constraints, or domain nuance. Treat this artifact as a structured draft for practitioner review, not a substitute for research with real users.

- [ ] Reviewed and approved by a qualified human reviewer
