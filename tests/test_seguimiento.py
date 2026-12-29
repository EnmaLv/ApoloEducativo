"""Pruebas unitarias para el copiloto continuo en tiempo real (Wave 5B)."""
import json
import time
import unittest
from unittest.mock import patch

from asistente.escritorio import accion
from asistente.escritorio.accion import FocoCambiado, sincronizar_texto_incremental
from asistente.herramientas import REGISTRO, Contexto
from asistente.herramientas import seguimiento as herr_seguimiento  # noqa: F401 - registra herramientas
from asistente.llm import ErrorLLM
from asistente.voz.seguimiento import (
    SEGUIMIENTO,
    GestorSeguimiento,
    ResultadoSeguimiento,
    _extraer_prefijo_estable,
    _parece_cierre_tentativo,
    _requiere_evaluacion_edicion_o_cierre,
)


class _LLMFalso:
    """LLM determinista que responde con una cola de salidas (dict JSON, str crudo o Exception)."""

    def __init__(self, respuestas):
        self._respuestas = list(respuestas)
        self.llamadas: list[dict] = []

    def completar(self, mensajes, herramientas=None):
        self.llamadas.append({"mensajes": mensajes, "herramientas": herramientas})
        if not self._respuestas:
            raise AssertionError("No quedan respuestas preparadas en _LLMFalso")
        siguiente = self._respuestas.pop(0)
        if isinstance(siguiente, Exception):
            raise siguiente
        if isinstance(siguiente, dict):
            return {"role": "assistant", "content": json.dumps(siguiente, ensure_ascii=False)}
        return {"role": "assistant", "content": str(siguiente)}


class _PantallaSimulada:
    """Simula `sincronizar_fn(texto_actual, texto_nuevo)` registrando cada transición."""

    def __init__(self, inicial: str = ""):
        self.texto = inicial
        self.transiciones: list[tuple[str, str]] = []

    def __call__(self, actual: str, nuevo: str) -> str:
        self.transiciones.append((actual, nuevo))
        self.texto = nuevo
        return nuevo


class TestPrefijoYHoldback(unittest.TestCase):
    def test_extraer_prefijo_estable(self):
        self.assertEqual(_extraer_prefijo_estable(""), "")
        self.assertEqual(_extraer_prefijo_estable("   "), "")
        # Palabra muy corta incompleta (< 4 chars) sin espacio ni puntuación -> retenida
        self.assertEqual(_extraer_prefijo_estable("Hol"), "")
        # Palabra >= 4 chars o con puntuación -> emitida de inmediato en tiempo real
        self.assertEqual(_extraer_prefijo_estable("Hola"), "Hola")
        self.assertEqual(_extraer_prefijo_estable("No,"), "No,")
        # Con espacio final -> todas las palabras son estables
        self.assertEqual(_extraer_prefijo_estable("Hola "), "Hola")
        # Dos o más palabras sin espacio final -> descarta la última solo si es muy corta (< 4 chars)
        self.assertEqual(_extraer_prefijo_estable("Nos vemos el mar"), "Nos vemos el")
        self.assertEqual(_extraer_prefijo_estable("Nos vemos el mart"), "Nos vemos el mart")
        self.assertEqual(_extraer_prefijo_estable("Nos vemos el martes "), "Nos vemos el martes")
        # Una sola palabra larga se conserva
        self.assertEqual(_extraer_prefijo_estable("extraordinario"), "extraordinario")

    def test_holdback_cierre_y_edicion_sin_falsos_positivos(self):
        for frase in (
            "no perdón quise decir jueves",
            "ya terminé de dictar",
            "deja de escribir por favor",
            "para de escribir",
            "listo hasta ahí",
            "borra la última palabra",
            "detén esto",
        ):
            self.assertTrue(_parece_cierre_tentativo(frase), f"Debió retener: {frase!r}")

        for frase in (
            "nos vemos el martes a las tres",
            "el borrador del informe está casi listo",
            "llevo un paraguas para la lluvia",
        ):
            self.assertFalse(_parece_cierre_tentativo(frase), f"No debió retener: {frase!r}")


class TestSeguimientoParcial(unittest.TestCase):
    def test_streaming_parcial_throttle_y_holdback(self):
        gestor = GestorSeguimiento(intervalo_parcial=0.16)
        pantalla = _PantallaSimulada()

        # Inactivo -> no escribe nada
        self.assertIsNone(gestor.procesar_parcial("Hola mundo ", pantalla, ahora=1.0))
        self.assertEqual(pantalla.transiciones, [])

        gestor.iniciar("Transcribir en vivo", modo="dictado_vivo")

        # Primera actualización estable: descarta última palabra incompleta ("mun")
        res1 = gestor.procesar_parcial("Hola mun", pantalla, ahora=1.00)
        self.assertEqual(res1, "Hola")
        self.assertEqual(pantalla.texto, "Hola")

        # Llamada demasiado rápida (< 0.16 s) -> throttled
        res_rapida = gestor.procesar_parcial("Hola mundo bonito ", pantalla, ahora=1.05)
        self.assertIsNone(res_rapida)
        self.assertEqual(pantalla.texto, "Hola")

        # Pasado el intervalo -> actualiza en vivo
        res2 = gestor.procesar_parcial("Hola mundo bonito ", pantalla, ahora=1.20)
        self.assertEqual(res2, "Hola mundo bonito")
        self.assertEqual(pantalla.transiciones, [("", "Hola"), ("Hola", "Hola mundo bonito")])

        # Prefijo de autocorrección o cierre -> retenido sin ensuciar la pantalla
        self.assertIsNone(gestor.procesar_parcial("no perdón quise decir ", pantalla, ahora=1.50))
        self.assertIsNone(gestor.procesar_parcial("ya terminé de dictar ", pantalla, ahora=1.80))
        self.assertEqual(pantalla.texto, "Hola mundo bonito")

    def test_parcial_ignorado_en_sintesis_y_acciones(self):
        pantalla = _PantallaSimulada()
        for modo in ("sintesis_viva", "acciones_vivas"):
            gestor = GestorSeguimiento()
            gestor.iniciar("Objetivo continuo", modo=modo)
            self.assertIsNone(gestor.procesar_parcial("Hola mundo en vivo ", pantalla, ahora=1.0))
        self.assertEqual(pantalla.transiciones, [])

    def test_parcial_monotonico_sin_backspaces_y_reconciliacion_final(self):
        gestor = GestorSeguimiento()  # default 0.05 s
        self.assertEqual(gestor.intervalo_parcial, 0.05)
        gestor.iniciar("Dictado fluido", modo="dictado_vivo")
        pantalla = _PantallaSimulada()
        llm = _LLMFalso([])

        # 1) Avance inicial palabra a palabra
        self.assertEqual(gestor.procesar_parcial("hola mi nombre ", pantalla, ahora=1.00), "Hola mi nombre")
        # 2) Hipótesis intermedia se encoge momentáneamente -> 0 retrocesos, se ignora
        self.assertIsNone(gestor.procesar_parcial("hola mi ", pantalla, ahora=1.10))
        self.assertEqual(pantalla.texto, "Hola mi nombre")
        # 3) Vuelve a crecer -> avanza solo hacia adelante
        self.assertEqual(
            gestor.procesar_parcial("hola mi nombre es ", pantalla, ahora=1.20),
            "Hola mi nombre es",
        )
        # Todas las transiciones parciales fueron append-only (monotónicas)
        for ant, nvo in pantalla.transiciones:
            self.assertTrue(nvo.startswith(ant), f"No debía retroceder: {ant!r} -> {nvo!r}")

        # 4) La cláusula final reconcilia cualquier ajuste limpiamente en 0 ms (0 llamadas LLM)
        res = gestor.procesar_clausula_final("hola mi nombre es Apolo.", llm, pantalla)
        self.assertEqual(len(llm.llamadas), 0)
        self.assertEqual(res.accion, "continuar")
        self.assertEqual(res.texto_pantalla, "Hola mi nombre es Apolo.")
        self.assertEqual(pantalla.texto, "Hola mi nombre es Apolo.")

    def test_ya_esta_falso_positivo_vs_cierres_naturales(self):
        gestor = GestorSeguimiento()
        gestor.iniciar("Dictado continuo", modo="dictado_vivo")
        pantalla = _PantallaSimulada()
        llm = _LLMFalso([])  # No debe llamarse en la ruta directa 0 ms

        # "No, ya, esta computadora es rápida" -> NO es cierre, ruta directa 0 ms
        self.assertFalse(_parece_cierre_tentativo("No, ya, esta computadora es rápida"))
        self.assertFalse(_requiere_evaluacion_edicion_o_cierre("No, ya, esta computadora es rápida"))
        r1 = gestor.procesar_clausula_final("No, ya, esta computadora es rápida", llm, pantalla)
        self.assertEqual(len(llm.llamadas), 0)
        self.assertEqual(r1.accion, "continuar")
        self.assertEqual(r1.texto_pantalla, "No, ya, esta computadora es rápida")

        # "Ya está." -> sí detiene limpiamente (incluso sin LLM)
        self.assertTrue(_requiere_evaluacion_edicion_o_cierre("Ya está."))
        r_fin1 = gestor.procesar_clausula_final("Ya está.", None, pantalla)
        self.assertEqual(r_fin1.accion, "detener")
        self.assertFalse(gestor.activo)
        self.assertEqual(r_fin1.texto_pantalla, "No, ya, esta computadora es rápida")

        # "ya no estés en modo dictado" -> detiene localmente en 0 ms sin LLM
        gestor2 = GestorSeguimiento()
        gestor2.iniciar("Dictado continuo", modo="dictado_vivo", texto_inicial="Hola.")
        pantalla2 = _PantallaSimulada(inicial="Hola.")
        self.assertTrue(_requiere_evaluacion_edicion_o_cierre("ya no estés en modo dictado"))
        r_fin2 = gestor2.procesar_clausula_final("ya no estés en modo dictado", None, pantalla2)
        self.assertEqual(r_fin2.accion, "detener")
        self.assertFalse(gestor2.activo)
        self.assertEqual(r_fin2.texto_pantalla, "Hola.")


class TestSeguimientoClausulaFinal(unittest.TestCase):
    def test_dictado_vivo_y_autocorreccion_al_vuelo(self):
        gestor = GestorSeguimiento()
        gestor.iniciar("Transcribir y autocorregir al vuelo", modo="dictado_vivo")
        pantalla = _PantallaSimulada()
        llm = _LLMFalso([
            {
                "decision": "actualizar",
                "texto_actualizado": "Nos vemos el jueves a las 5.",
                "respuesta_voz": "",
            },
        ])

        # Frase normal -> ruta directa 0 ms sin llamar al LLM
        r1 = gestor.procesar_clausula_final("Nos vemos el martes a las tres", llm, pantalla)
        self.assertEqual(r1, ResultadoSeguimiento(
            accion="continuar",
            texto_pantalla="Nos vemos el martes a las tres",
            respuesta_voz="",
        ))
        self.assertEqual(len(llm.llamadas), 0)
        self.assertEqual(gestor.texto_confirmado, "Nos vemos el martes a las tres")
        self.assertEqual(pantalla.texto, "Nos vemos el martes a las tres")

        # Autocorrección hablada -> activa evaluación semántica con LLM
        r2 = gestor.procesar_clausula_final(
            "ah no perdón quise decir el jueves a las cinco",
            llm,
            pantalla,
        )
        self.assertEqual(len(llm.llamadas), 1)
        self.assertEqual(r2.accion, "continuar")
        self.assertEqual(r2.respuesta_voz, "")
        self.assertEqual(r2.texto_pantalla, "Nos vemos el jueves a las 5.")
        self.assertEqual(gestor.texto_confirmado, "Nos vemos el jueves a las 5.")
        # Verifica la transición limpia de la frase antigua a la corregida
        self.assertEqual(
            pantalla.transiciones[-1],
            ("Nos vemos el martes a las tres", "Nos vemos el jueves a las 5."),
        )

    def test_cierre_natural_hace_rollback_de_palabras_tentativas(self):
        frases_cierre = (
            ("ya terminé de dictar", "Nos vemos el jueves. ya termine"),
            ("para ahora de escribir", "Nos vemos el jueves. para ahora"),
            ("listo hasta ahí", "Nos vemos el jueves. listo hasta"),
        )
        for frase, pantalla_sucia in frases_cierre:
            with self.subTest(frase=frase):
                gestor = GestorSeguimiento()
                gestor.iniciar("Dictado continuo", modo="dictado_vivo", texto_inicial="Nos vemos el jueves.")
                # Simula que el streaming parcial alcanzó a escribir palabras de cierre antes de la pausa
                gestor.texto_en_pantalla = pantalla_sucia
                pantalla = _PantallaSimulada(inicial=pantalla_sucia)
                llm = _LLMFalso([
                    {
                        "decision": "detener",
                        "texto_actualizado": "Nos vemos el jueves.",
                        "respuesta_voz": "Listo.",
                    }
                ])

                res = gestor.procesar_clausula_final(frase, llm, pantalla)
                self.assertFalse(gestor.activo)
                self.assertEqual(res.accion, "detener")
                self.assertEqual(res.respuesta_voz, "Listo.")
                self.assertEqual(res.texto_pantalla, "Nos vemos el jueves.")
                self.assertEqual(pantalla.texto, "Nos vemos el jueves.")
                self.assertEqual(pantalla.transiciones, [(pantalla_sucia, "Nos vemos el jueves.")])

    def test_cambio_de_tarea_natural_con_rollback(self):
        gestor = GestorSeguimiento()
        gestor.iniciar("Dictado continuo", modo="dictado_vivo", texto_inicial="Lista de pendientes.")
        gestor.texto_en_pantalla = "Lista de pendientes. deja de escribir"
        pantalla = _PantallaSimulada(inicial=gestor.texto_en_pantalla)
        llm = _LLMFalso([
            {
                "decision": "cambiar_tarea",
                "texto_actualizado": "Lista de pendientes.",
                "nueva_peticion": "abre YouTube",
                "respuesta_voz": "",
            }
        ])

        res = gestor.procesar_clausula_final("deja de escribir y abre YouTube", llm, pantalla)
        self.assertFalse(gestor.activo)
        self.assertEqual(res.accion, "cambiar_tarea")
        self.assertEqual(res.nueva_peticion, "abre YouTube")
        self.assertEqual(res.texto_pantalla, "Lista de pendientes.")
        self.assertEqual(pantalla.texto, "Lista de pendientes.")

    def test_sintesis_viva_actualiza_resumen_en_dos_parrafos(self):
        gestor = GestorSeguimiento()
        gestor.iniciar("Construir un resumen por viñetas de lo que explico", modo="sintesis_viva")
        pantalla = _PantallaSimulada()
        llm = _LLMFalso([
            {
                "decision": "actualizar",
                "texto_actualizado": "- Objetivo: lanzar versión beta en mayo.",
                "respuesta_voz": "",
            },
            {
                "decision": "actualizar",
                "texto_actualizado": (
                    "- Objetivo: lanzar versión beta en mayo.\n"
                    "- Prioridad: estabilidad de voz y pruebas automáticas."
                ),
                "respuesta_voz": "",
            },
        ])

        # El streaming parcial no escribe muletillas crudas en modo sintesis_viva
        self.assertIsNone(gestor.procesar_parcial("eh bueno queremos lanzar ", pantalla, ahora=1.0))

        r1 = gestor.procesar_clausula_final(
            "Bueno, la idea principal es que queremos lanzar la versión beta en mayo.",
            llm,
            pantalla,
        )
        r2 = gestor.procesar_clausula_final(
            "Y lo más prioritario antes de salir es asegurar la estabilidad de voz y las pruebas automáticas.",
            llm,
            pantalla,
        )
        self.assertEqual(r1.accion, "continuar")
        self.assertEqual(r1.respuesta_voz, "")
        self.assertEqual(r2.accion, "continuar")
        self.assertEqual(r2.respuesta_voz, "")
        self.assertIn("lanzar versión beta en mayo", r2.texto_pantalla)
        self.assertIn("estabilidad de voz", r2.texto_pantalla)
        self.assertEqual(len(pantalla.transiciones), 2)

    def test_acciones_vivas_mapa_de_ideas_en_paint(self):
        gestor = GestorSeguimiento()
        gestor.iniciar("Ir dibujando nodos y ramas de un mapa de ideas en Paint", modo="acciones_vivas")
        pantalla = _PantallaSimulada()
        acciones_ejecutadas: list[str] = []

        def ejecutar_agente(instruccion: str) -> str:
            acciones_ejecutadas.append(instruccion)
            return "ok"

        llm = _LLMFalso([
            {
                "decision": "actuar",
                "instruccion_accion": "En Paint, dibuja el nodo central con la etiqueta 'Proyecto Apolo'.",
                "respuesta_voz": "",
            },
            {
                "decision": "actuar",
                "instruccion_accion": "En Paint, agrega una rama desde el centro hacia el nodo 'Voz en vivo'.",
                "respuesta_voz": "",
            },
            {
                "decision": "detener",
                "respuesta_voz": "Listo.",
            },
        ])

        r1 = gestor.procesar_clausula_final("El tema central es Proyecto Apolo", llm, pantalla, ejecutar_agente)
        r2 = gestor.procesar_clausula_final("Agrega una rama para voz en vivo", llm, pantalla, ejecutar_agente)
        r3 = gestor.procesar_clausula_final("Listo hasta ahí, quedó súper bien", llm, pantalla, ejecutar_agente)

        self.assertEqual(r1.accion, "continuar")
        self.assertEqual(r1.respuesta_voz, "")
        self.assertEqual(r2.accion, "continuar")
        self.assertEqual(r2.respuesta_voz, "")
        self.assertEqual(r3.accion, "detener")
        self.assertEqual(r3.respuesta_voz, "Listo.")
        self.assertFalse(gestor.activo)
        self.assertEqual(len(acciones_ejecutadas), 2)
        self.assertIn("Proyecto Apolo", acciones_ejecutadas[0])
        self.assertIn("Voz en vivo", acciones_ejecutadas[1])

    def test_fallback_resiliente_json_invalido_y_fences_y_ruido(self):
        gestor = GestorSeguimiento()
        gestor.iniciar("Resumen libre", modo="sintesis_viva")
        pantalla = _PantallaSimulada()
        llm = _LLMFalso([
            "```json\n{\"decision\": \"actualizar\", \"texto_actualizado\": \"- Primera frase.\", \"respuesta_voz\": \"\"}\n```",
            "esto no es json válido",
            RuntimeError("fallo temporal de red"),
        ])

        # Ruido o vacío -> ignorado sin consumir llamadas del LLM
        r_ruido = gestor.procesar_clausula_final("   ... eh ", llm, pantalla)
        self.assertEqual(r_ruido.accion, "continuar")
        self.assertEqual(len(llm.llamadas), 0)

        # JSON con cercas ```json -> parseado correctamente
        r1 = gestor.procesar_clausula_final("primera frase", llm, pantalla)
        self.assertEqual(r1.texto_pantalla, "- Primera frase.")

        # Respuesta no JSON -> fallback limpio que agrega sin perder texto
        r2 = gestor.procesar_clausula_final("segunda frase", llm, pantalla)
        self.assertEqual(r2.accion, "continuar")
        self.assertEqual(r2.texto_pantalla, "- Primera frase.\n- segunda frase")

        # Excepción del LLM -> fallback limpio sin crashear
        r3 = gestor.procesar_clausula_final("tercera frase", llm, pantalla)
        self.assertEqual(r3.accion, "continuar")
        self.assertEqual(r3.texto_pantalla, "- Primera frase.\n- segunda frase\n- tercera frase")

    def test_procesar_clausula_final_es_noop_si_se_detuvo_durante_llm(self):
        casos = [
            ("dictado_vivo", {"decision": "actualizar", "texto_actualizado": "Cambio no deseado", "respuesta_voz": ""}),
            ("dictado_vivo", {"decision": "detener", "texto_actualizado": "Rollback no deseado", "respuesta_voz": "Listo."}),
            ("dictado_vivo", {"decision": "cambiar_tarea", "texto_actualizado": "Rollback", "nueva_peticion": "abre chrome", "respuesta_voz": ""}),
            ("acciones_vivas", {"decision": "actuar", "instruccion_accion": "Dibuja un círculo", "respuesta_voz": ""}),
        ]
        for modo, resp_llm in casos:
            with self.subTest(modo=modo, decision=resp_llm["decision"]):
                gestor = GestorSeguimiento()
                gestor.iniciar("Objetivo prueba", modo=modo, texto_inicial="Base.")
                gestor.texto_en_pantalla = "Base. borrador"
                pantalla = _PantallaSimulada(inicial="Base. borrador")
                acciones_llamadas: list[str] = []

                class _LLMQueDetieneEnVuelo:
                    def completar(self, mensajes, herramientas=None):
                        gestor.detener()
                        return {"role": "assistant", "content": json.dumps(resp_llm, ensure_ascii=False)}

                res = gestor.procesar_clausula_final(
                    "corrige la cláusula en vuelo",
                    _LLMQueDetieneEnVuelo(),
                    pantalla,
                    ejecutar_agente_fn=lambda inst: acciones_llamadas.append(inst) or "ok",
                )
                self.assertFalse(gestor.activo)
                self.assertEqual(res, ResultadoSeguimiento(
                    accion="detener",
                    texto_pantalla="Base. borrador",
                    respuesta_voz="",
                ))
                self.assertEqual(pantalla.transiciones, [])
                self.assertEqual(acciones_llamadas, [])

    def test_dictado_directo_sin_llm_para_frases_normales(self):
        gestor = GestorSeguimiento()
        gestor.iniciar("Dictado en tiempo real", modo="dictado_vivo")
        pantalla = _PantallaSimulada()
        llm = _LLMFalso([])  # Si se llamara, fallaría con AssertionError

        self.assertFalse(_requiere_evaluacion_edicion_o_cierre("Estoy probando una IA en tiempo real."))
        t0 = time.monotonic()
        r1 = gestor.procesar_clausula_final("Estoy probando una IA en tiempo real.", llm, pantalla)
        duracion = time.monotonic() - t0

        self.assertEqual(len(llm.llamadas), 0)
        self.assertLess(duracion, 0.2)
        self.assertEqual(r1.accion, "continuar")
        self.assertEqual(r1.texto_pantalla, "Estoy probando una IA en tiempo real.")
        self.assertEqual(gestor.texto_en_pantalla, "Estoy probando una IA en tiempo real.")

        # Limpieza de muletillas de borde + mayúscula tras punto final
        r2 = gestor.procesar_clausula_final("eh funciona súper rápido mmm", llm, pantalla)
        self.assertEqual(len(llm.llamadas), 0)
        self.assertEqual(r2.texto_pantalla, "Estoy probando una IA en tiempo real. Funciona súper rápido")

    def test_fallback_local_inteligente_ante_caida_503_borra_y_detiene(self):
        gestor = GestorSeguimiento()
        gestor.iniciar(
            "Dictado en Bloc de notas",
            modo="dictado_vivo",
            texto_inicial="Estoy probando una IA en tiempo real.",
        )
        pantalla = _PantallaSimulada(inicial="Estoy probando una IA en tiempo real.")
        llm_caido = _LLMFalso([
            ErrorLLM("503 Service Unavailable"),
            ErrorLLM("503 Service Unavailable"),
            ErrorLLM("503 Service Unavailable"),
            ErrorLLM("503 Service Unavailable"),
        ])

        # 1) Borrar frase concreta sin volcar la orden al documento
        r_borra = gestor.procesar_clausula_final("Borra lo que dice en tiempo real.", llm_caido, pantalla)
        self.assertEqual(r_borra.accion, "continuar")
        self.assertEqual(r_borra.texto_pantalla, "Estoy probando una IA.")
        self.assertNotIn("borra", r_borra.texto_pantalla.lower())

        # 2) Reemplazar A por B en modo offline
        r_cambia = gestor.procesar_clausula_final("Cambia IA por asistente", llm_caido, pantalla)
        self.assertEqual(r_cambia.accion, "continuar")
        self.assertEqual(r_cambia.texto_pantalla, "Estoy probando una asistente.")

        # 3) Nueva línea en modo offline
        r_nl = gestor.procesar_clausula_final("nueva línea", llm_caido, pantalla)
        self.assertEqual(r_nl.accion, "continuar")
        self.assertEqual(r_nl.texto_pantalla, "Estoy probando una asistente.\n")

        # 4) Cierre natural con todos los LLMs caídos
        r_fin = gestor.procesar_clausula_final("deja de escribir", llm_caido, pantalla)
        self.assertEqual(r_fin.accion, "detener")
        self.assertFalse(gestor.activo)
        self.assertEqual(r_fin.respuesta_voz, "Listo.")
        self.assertNotIn("deja de escribir", pantalla.texto.lower())

    def test_guarda_foco_hwnd_impide_borrar_o_escribir_en_otra_ventana(self):
        enviados: list = []

        def _fake_send(evs):
            enviados.extend(evs)
            return len(evs)

        with patch.object(accion, "ES_WINDOWS", True), patch.object(
            accion.FRENO, "iniciar"
        ), patch.object(accion, "_enviar_inputs", side_effect=_fake_send), patch.object(
            accion.time, "sleep"
        ):
            # 1) Directamente en sincronizar_texto_incremental: Alt-Tab (1001 -> 2002) bloquea 0 teclas
            with patch.object(accion, "ventana_activa_id", return_value=2002):
                with self.assertRaises(FocoCambiado):
                    sincronizar_texto_incremental(
                        "Estoy probando una IA en tiempo real.",
                        "Estoy probando una IA.",
                        hwnd_objetivo=1001,
                    )
            self.assertEqual(enviados, [])

            # 2) Guarda por antigüedad descarta ediciones tardías sin pulsar teclas
            with patch.object(accion, "ventana_activa_id", return_value=1001):
                with self.assertRaises(FocoCambiado):
                    sincronizar_texto_incremental(
                        "Hola",
                        "Hola mundo",
                        hwnd_objetivo=1001,
                        marca_origen=time.monotonic() - 10.0,
                        max_edad_s=3.5,
                    )
            self.assertEqual(enviados, [])

            # 3) Integrado con GestorSeguimiento: pausa sin corromper texto ni enviar Backspaces
            with patch("asistente.voz.seguimiento.titulo_ventana_id", return_value="Sin título: Bloc de notas"):
                gestor = GestorSeguimiento()
                gestor.iniciar(
                    "Dictado en Notepad",
                    modo="dictado_vivo",
                    texto_inicial="Estoy probando una IA en tiempo real.",
                    hwnd_objetivo=1001,
                )

            llm_caido = _LLMFalso([ErrorLLM("503 Service Unavailable")])
            with patch.object(accion, "ventana_activa_id", return_value=2002):
                res_pausa = gestor.procesar_clausula_final(
                    "Borra lo que dice en tiempo real.",
                    llm_caido,
                    sincronizar_texto_incremental,
                )
            self.assertEqual(enviados, [])
            self.assertTrue(res_pausa.foco_pausado)
            self.assertEqual(res_pausa.accion, "foco_pausado")
            self.assertTrue(gestor.activo)
            self.assertEqual(gestor.texto_en_pantalla, "Estoy probando una IA en tiempo real.")
            self.assertEqual(gestor.texto_confirmado, "Estoy probando una IA en tiempo real.")

            # 4) Al volver a la ventana fijada (1001), la edición procede con normalidad
            llm_caido2 = _LLMFalso([ErrorLLM("503 Service Unavailable")])
            with patch.object(accion, "ventana_activa_id", return_value=1001):
                res_ok = gestor.procesar_clausula_final(
                    "Borra lo que dice en tiempo real.",
                    llm_caido2,
                    sincronizar_texto_incremental,
                )
            self.assertEqual(res_ok.accion, "continuar")
            self.assertFalse(res_ok.foco_pausado)
            self.assertEqual(res_ok.texto_pantalla, "Estoy probando una IA.")
            self.assertGreater(len(enviados), 0)

    def test_autoadopcion_hwnd_en_primera_palabra_y_bloqueo_despues(self):
        enviados: list = []

        def _fake_send(evs):
            enviados.extend(evs)
            return len(evs)

        titulos = {1001: "Sin título - Terminal", 2002: "Sin título: Bloc de notas", 3003: "Navegador"}

        with patch.object(accion, "ES_WINDOWS", True), patch.object(
            accion.FRENO, "iniciar"
        ), patch.object(accion, "_enviar_inputs", side_effect=_fake_send), patch.object(
            accion.time, "sleep"
        ), patch(
            "asistente.voz.seguimiento.titulo_ventana_id",
            side_effect=lambda h: titulos.get(h, ""),
        ):
            with patch("asistente.voz.seguimiento.ventana_activa_id", return_value=1001):
                gestor = GestorSeguimiento()
                gestor.iniciar("Dictado", modo="dictado_vivo")
                self.assertEqual(gestor.hwnd_objetivo, 1001)

            # Antes de la primera palabra (texto_en_pantalla == ""), el foco pasó a Notepad (2002) -> auto-adopta
            with patch("asistente.voz.seguimiento.ventana_activa_id", return_value=2002), patch.object(
                accion, "ventana_activa_id", return_value=2002
            ):
                r1 = gestor.procesar_clausula_final("Hola mundo", None, sincronizar_texto_incremental)

            self.assertEqual(r1.accion, "continuar")
            self.assertEqual(gestor.hwnd_objetivo, 2002)
            self.assertEqual(gestor.texto_en_pantalla, "Hola mundo")
            self.assertGreater(len(enviados), 0)

            # Una vez que ya hay texto en pantalla, cambiar a 3003 DEBE bloquear con FocoCambiado
            enviados.clear()
            with patch("asistente.voz.seguimiento.ventana_activa_id", return_value=3003), patch.object(
                accion, "ventana_activa_id", return_value=3003
            ):
                r2 = gestor.procesar_clausula_final("Segunda frase", None, sincronizar_texto_incremental)

            self.assertEqual(r2.accion, "foco_pausado")
            self.assertTrue(r2.foco_pausado)
            self.assertEqual(gestor.hwnd_objetivo, 2002)
            self.assertEqual(enviados, [])


class TestHerramientasSeguimiento(unittest.TestCase):
    def tearDown(self):
        SEGUIMIENTO.detener()

    def test_registro_y_ejecucion_de_herramientas(self):
        self.assertIn("iniciar_seguimiento_en_vivo", REGISTRO)
        self.assertIn("detener_seguimiento_en_vivo", REGISTRO)

        esquema_inicio = REGISTRO["iniciar_seguimiento_en_vivo"].esquema()["function"]
        props = esquema_inicio["parameters"]["properties"]
        self.assertEqual(esquema_inicio["parameters"]["required"], ["objetivo"])
        self.assertIn("objetivo", props)
        self.assertEqual(
            props["modo"]["enum"],
            ["dictado_vivo", "sintesis_viva", "acciones_vivas"],
        )

        ctx = Contexto(confirmar=lambda _: True)
        salida_inicio = REGISTRO["iniciar_seguimiento_en_vivo"].funcion(
            ctx,
            objetivo="Armar un resumen mientras explico el proyecto",
            modo="sintesis_viva",
        )
        self.assertTrue(SEGUIMIENTO.activo)
        self.assertEqual(SEGUIMIENTO.modo, "sintesis_viva")
        self.assertIn("sintesis_viva", salida_inicio)

        salida_fin = REGISTRO["detener_seguimiento_en_vivo"].funcion(ctx)
        self.assertFalse(SEGUIMIENTO.activo)
        self.assertIn("detenido", salida_fin.lower())


if __name__ == "__main__":
    unittest.main()
