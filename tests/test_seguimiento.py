"""Pruebas unitarias para el copiloto continuo en tiempo real (Wave 5B)."""
import json
import unittest

from asistente.herramientas import REGISTRO, Contexto
from asistente.herramientas import seguimiento as herr_seguimiento  # noqa: F401 - registra herramientas
from asistente.voz.seguimiento import (
    SEGUIMIENTO,
    GestorSeguimiento,
    ResultadoSeguimiento,
    _extraer_prefijo_estable,
    _parece_cierre_tentativo,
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
        # Palabra corta incompleta sin espacio final -> retenida para evitar parpadeo
        self.assertEqual(_extraer_prefijo_estable("Hola"), "")
        # Con espacio final -> todas las palabras son estables
        self.assertEqual(_extraer_prefijo_estable("Hola "), "Hola")
        # Dos o más palabras sin espacio final -> descarta la última todavía en formación
        self.assertEqual(_extraer_prefijo_estable("Nos vemos el mar"), "Nos vemos el")
        self.assertEqual(_extraer_prefijo_estable("Nos vemos el martes "), "Nos vemos el martes")
        # Una sola palabra larga (>= 6 caracteres) se conserva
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


class TestSeguimientoClausulaFinal(unittest.TestCase):
    def test_dictado_vivo_y_autocorreccion_al_vuelo(self):
        gestor = GestorSeguimiento()
        gestor.iniciar("Transcribir y autocorregir al vuelo", modo="dictado_vivo")
        pantalla = _PantallaSimulada()
        llm = _LLMFalso([
            {
                "decision": "actualizar",
                "texto_actualizado": "Nos vemos el martes a las 3.",
                "respuesta_voz": "",
            },
            {
                "decision": "actualizar",
                "texto_actualizado": "Nos vemos el jueves a las 5.",
                "respuesta_voz": "",
            },
        ])

        r1 = gestor.procesar_clausula_final("Nos vemos el martes a las tres", llm, pantalla)
        self.assertEqual(r1, ResultadoSeguimiento(
            accion="continuar",
            texto_pantalla="Nos vemos el martes a las 3.",
            respuesta_voz="",
        ))
        self.assertEqual(gestor.texto_confirmado, "Nos vemos el martes a las 3.")
        self.assertEqual(pantalla.texto, "Nos vemos el martes a las 3.")

        r2 = gestor.procesar_clausula_final(
            "ah no perdón quise decir el jueves a las cinco",
            llm,
            pantalla,
        )
        self.assertEqual(r2.accion, "continuar")
        self.assertEqual(r2.respuesta_voz, "")
        self.assertEqual(r2.texto_pantalla, "Nos vemos el jueves a las 5.")
        self.assertEqual(gestor.texto_confirmado, "Nos vemos el jueves a las 5.")
        # Verifica la transición limpia de la frase antigua a la corregida
        self.assertEqual(
            pantalla.transiciones[-1],
            ("Nos vemos el martes a las 3.", "Nos vemos el jueves a las 5."),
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
        gestor.iniciar("Dictado libre", modo="dictado_vivo")
        pantalla = _PantallaSimulada()
        llm = _LLMFalso([
            "```json\n{\"decision\": \"actualizar\", \"texto_actualizado\": \"Primera frase.\", \"respuesta_voz\": \"\"}\n```",
            "esto no es json válido",
            RuntimeError("fallo temporal de red"),
        ])

        # Ruido o vacío -> ignorado sin consumir llamadas del LLM
        r_ruido = gestor.procesar_clausula_final("   ... eh ", llm, pantalla)
        self.assertEqual(r_ruido.accion, "continuar")
        self.assertEqual(len(llm.llamadas), 0)

        # JSON con cercas ```json -> parseado correctamente
        r1 = gestor.procesar_clausula_final("primera frase", llm, pantalla)
        self.assertEqual(r1.texto_pantalla, "Primera frase.")

        # Respuesta no JSON -> fallback limpio que agrega sin perder texto
        r2 = gestor.procesar_clausula_final("segunda frase", llm, pantalla)
        self.assertEqual(r2.accion, "continuar")
        self.assertEqual(r2.texto_pantalla, "Primera frase. segunda frase")

        # Excepción del LLM -> fallback limpio sin crashear
        r3 = gestor.procesar_clausula_final("tercera frase", llm, pantalla)
        self.assertEqual(r3.accion, "continuar")
        self.assertEqual(r3.texto_pantalla, "Primera frase. segunda frase tercera frase")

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
                    "cláusula en vuelo",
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
