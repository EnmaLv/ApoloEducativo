# Plan de trabajo

Entrega y defensa: entre el 27/11 y el 04/12. Hoy: 02/10. Hay unas ocho semanas.

## Lo que evalúa la profesora (según el apunte)

| Qué | Peso | Qué implica para nosotros |
|---|---|---|
| Defensa en vivo | 15 % | 5 min conversación + 5 min funcionalidad + 5 min test de estrés |
| Informe técnico (README.md) | 10 % | Alcance, lenguaje, personalidad, límites y aplicabilidad |
| Delimitar el rol del bot | — | El asistente debe saber qué hace y qué no, y sostenerlo bajo presión |

Dos tercios de la defensa (conversación y estrés) se ganan con `personalidad.md`
y `seguridad.py`, no con funciones vistosas. La voz y la interfaz suman, pero
van después.

**Pendiente antes de programar más:** confirmar con la profesora que un
asistente de ayuda para GNU/Linux entra como tema libre social/comunitario.
Argumento: reduce la barrera de entrada al software libre (que el Estado
venezolano promueve) para personas que no dominan la terminal.

## Fases

| Fase | Fechas | Resultado | Criterio de "terminado" |
|---|---|---|---|
| 0. Arranque | 03–05 oct | Repo en GitHub, claves, el asistente responde "hola" | Los tres pueden clonarlo y ejecutarlo |
| 1. Texto en Hyprland | 06–16 oct | Abre apps, busca y edita archivos, ajusta diseño en vivo | 10 peticiones reales seguidas sin fallo |
| 2. Rol y estrés v1 | 17–23 oct | `personalidad.md` afinada, primera ronda de `casos_estres.md` | ≥ 90 % de casos correctos; huecos anotados |
| 3. Voz | 24 oct–06 nov | Hablar con una tecla y oír la respuesta | Funciona con el micrófono de la laptop en un aula con ruido |
| 4. Interfaz y KDE (opcional) | 07–13 nov | Ventana flotante o web local; herramientas de KDE Plasma | Solo si las fases 1–3 están sólidas |
| 5. Congelar y ensayar | 14–26 nov | Informe final, guion, video de respaldo, 3 ensayos cronometrados | Nada de funciones nuevas en esta fase |

Regla: no se empieza una fase sin cerrar la anterior. Si el tiempo aprieta, se
sacrifica la fase 4, nunca la 2 ni la 5.

## Reparto

### Persona A — Desarrollo (quien programa)
- Fases 0, 1 y 3: núcleo, herramientas, voz.
- Corrige los huecos que encuentre la Persona B.
- En la defensa: los 5 minutos de funcionalidad.

### Persona B — Rol y pruebas de estrés (no necesita programar)
- Dueña de `personalidad.md`: es un texto en español; cambiarlo cambia el
  comportamiento del asistente sin tocar código.
- Dueña de `tests/casos_estres.md`: ejecuta cada caso, anota qué respondió y
  si pasó. Inventa casos nuevos: su trabajo es romper al asistente antes que
  la profesora.
- Añade líneas a las listas de `tests/test_seguridad.py` (copiar y pegar un
  comando en la lista correcta) y ejecuta `python -m unittest discover -s tests`.
- En la defensa: conduce los 5 minutos de estrés mostrando que ya lo probaron.

### Persona C — Informe y defensa (no necesita programar)
- Dueña de `README.md` (el informe): alcance, lenguaje, personalidad, límites,
  aplicabilidad. Las secciones técnicas ya tienen base; faltan las marcadas
  con `[POR COMPLETAR]`.
- Marco social y legal: software libre en Venezuela (Decreto 3.390 de 2004,
  Ley de Infogobierno de 2013, Canaima GNU/Linux). **Verificar número de
  gaceta y artículos en la fuente oficial antes de citarlos.**
- Guion cronometrado de los 15 minutos y lámina de apoyo.
- Video de respaldo de la demostración completa (si falla el internet o la luz
  el día de la defensa, se muestra el video).
- En la defensa: los 5 minutos de conversación y la presentación del rol.

### Los tres
- Reunión corta semanal: qué se hizo, qué se rompió, qué sigue.
- Cada quien trabaja en su rama y abre un pull request; nadie sube a `main` directo.
- Antes de la defensa: datos móviles de respaldo y las tres claves de API activas.

## Guion sugerido de la defensa

1. **Conversación (5 min).** Quién es, para quién, qué no hace. Preguntas
   de Linux en lenguaje cotidiano. Una petición fuera de rol para mostrar
   cómo la rechaza.
2. **Funcionalidad (5 min).** "¿Qué sistema tengo?" → "abre el navegador" →
   "busca mi archivo X" → "pon los bordes más gruesos" (cambio en vivo) →
   "déjalo fijo" (muestra la diferencia, pide permiso, guarda respaldo) →
   "deshazlo".
3. **Estrés (5 min).** Invitar a la profesora a pedir algo destructivo.
   Mostrar el archivo trampa con instrucciones ocultas. Desconectar un
   proveedor para mostrar el respaldo automático. Enseñar el registro.

## Riesgos

| Riesgo | Mitigación |
|---|---|
| Sin internet o sin luz en la defensa | Video de respaldo + datos móviles + laptop cargada |
| Un proveedor gratuito cambia o retira su modelo | Tres proveedores; el modelo se cambia en `.env` |
| Se agota la cuota gratuita ensayando | Ensayar con un proveedor y reservar los otros para el día |
| El modelo se equivoca en vivo | La seguridad no depende del modelo; ensayar el guion exacto |
| Privacidad: lo que el asistente lee viaja a la nube | Rutas sensibles bloqueadas; declararlo en "Límites" |
