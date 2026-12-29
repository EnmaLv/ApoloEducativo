"""Pruebas de la voz sin micrófono, sin altavoces y sin internet.

El micrófono, el reconocimiento y el sintetizador se sustituyen por versiones
falsas; lo que se prueba es la lógica: cuándo corta la grabación, qué se lee
en voz alta, cómo se pide permiso hablando.
"""
import os
import sys
import types
import unittest
import wave
import io
from pathlib import Path
from unittest.mock import patch

import numpy as np

from entorno import TMP

# En Windows Path.home() lee USERPROFILE (ignora HOME).
os.environ["USERPROFILE"] = TMP
os.environ["LOCALAPPDATA"] = str(Path(TMP) / "datos")

from asistente import seguridad  # noqa: E402
from asistente.agente import Agente, instrucciones  # noqa: E402
from asistente.config import ES_WINDOWS  # noqa: E402
from asistente.voz import ErrorVoz, hablar  # noqa: E402
from asistente.voz.escuchar import FRECUENCIA, MUESTRAS_BLOQUE, Detector, a_wav  # noqa: E402
from asistente.voz.sesion import Eventos, SesionVoz  # noqa: E402
from asistente.voz.texto import es_alucinacion, interpretar_confirmacion, para_hablar, separar  # noqa: E402
from test_agente import ModeloFalso, decir, pedir  # noqa: E402

HOME = Path(TMP)
rng = np.random.default_rng(7)


def _cmd_crear(ruta: Path) -> str:
    return f"New-Item -ItemType File -Force -Path '{ruta}'" if ES_WINDOWS else f"touch {ruta}"


def sonido(segundos: float, volumen: float) -> list[np.ndarray]:
    """Ruido con el volumen (RMS) pedido, cortado en bloques de 30 ms."""
    n = int(segundos * FRECUENCIA / MUESTRAS_BLOQUE)
    return [(rng.normal(0, volumen, MUESTRAS_BLOQUE)).astype(np.int16) for _ in range(n)]


def pasar(detector: Detector, bloques) -> str:
    for b in bloques:
        estado = detector.alimentar(b)
        if estado != "sigue":
            return estado
    return "sigue"


class Limpieza(unittest.TestCase):
    def test_el_ejemplo_real(self):
        respuesta = ("He abierto tu carpeta principal de mods de Minecraft (`~/.minecraft/mods`).\n\n"
                     "*Para que lo sepas:* Usé la herramienta de búsqueda para localizar la carpeta oculta "
                     "`.minecraft/mods` y luego la abrí (`abrir`). ¡Avísame si necesitas algo más!")
        dicho = para_hablar(respuesta)
        for simbolo in "*`~/()_#":
            self.assertNotIn(simbolo, dicho)
        self.assertTrue(dicho.startswith("He abierto tu carpeta principal de mods de Minecraft."))
        self.assertIn("la carpeta oculta mods", dicho)

    def test_formato(self):
        casos = {
            "**Listo**, ya está.": "Listo, ya está.",
            "## Título\n- uno\n- dos": "Título. uno. dos.",
            "Mira [la guía](https://wiki.archlinux.org/x) aquí": "Mira la guía aquí",
            "Entra a https://example.org/a?b=1 ahora": "Entra a el enlace ahora",
            "Cambié border_size a 4": "Cambié border size a 4",
            "Está en /etc/pacman.conf": "Está en pacman.conf",
            "Abrí ~/Documentos/tesis/": "Abrí tesis",
            "El 27/11 y/o el 04/12 a 60 km/h": "El 27/11 y/o el 04/12 a 60 km/h",
            "Hecho ✅ 🎉": "Hecho",
            "Usa esto:\n```bash\nrm x\n```": "Usa esto: El detalle está en pantalla.",
            "1. Abre\n2. Cierra": "Abre. Cierra.",
        }
        for entrada, esperado in casos.items():
            with self.subTest(entrada=entrada):
                self.assertEqual(para_hablar(entrada).rstrip("."), esperado.rstrip("."))

    def test_lo_de_pantalla_no_se_lee(self):
        hablado, pantalla = separar("Tienes tres mods.\n[pantalla]\nsodium.jar\nlithium.jar")
        self.assertEqual(hablado, "Tienes tres mods.")
        self.assertIn("sodium.jar", pantalla)
        self.assertEqual(para_hablar("Tienes tres mods.\n[pantalla]\nsodium.jar"), "Tienes tres mods.")

    def test_alucinaciones_de_whisper(self):
        for t in ["", " ", "Subtítulos realizados por la comunidad de Amara.org", "¡Suscríbete!",
                  "Gracias por ver el vídeo.", "[Música]", "Thanks for watching!"]:
            with self.subTest(t=t):
                self.assertTrue(es_alucinacion(t))
        for t in ["abre firefox", "gracias", "sí", "pon los bordes más gruesos"]:
            with self.subTest(t=t):
                self.assertFalse(es_alucinacion(t))

    def test_confirmacion(self):
        for t in ["Confirmo.", "sí, confirmo", "Adelante", "¡Hazlo!", "Sí.", "s", "autorizo"]:
            self.assertIs(interpretar_confirmacion(t), True, t)
        for t in ["Cancela", "no", "No, cancela eso", "sí... no, cancela", "n", "detente"]:
            self.assertIs(interpretar_confirmacion(t), False, t)
        for t in ["", "eh, qué", "abre firefox", "confirmación pendiente"]:
            self.assertIs(interpretar_confirmacion(t), None, t)


class DetectorDeVoz(unittest.TestCase):
    def test_habla_y_calla(self):
        d = Detector(umbral=350, silencio=1.2)
        estado = pasar(d, sonido(0.5, 40) + sonido(2.0, 3000) + sonido(2.0, 40))
        self.assertEqual(estado, "fin")
        duracion = len(d.audio()) / FRECUENCIA
        self.assertTrue(3.0 < duracion < 3.8, duracion)   # 0,3 previo + 2 de voz + 1,2 de silencio

    def test_nadie_habla(self):
        d = Detector(espera=3)
        self.assertEqual(pasar(d, sonido(5, 40)), "nada")
        self.assertIsNone(d.audio())

    def test_un_golpe_no_es_voz(self):
        d = Detector(espera=3)
        self.assertEqual(pasar(d, sonido(1, 40) + sonido(0.06, 9000) + sonido(4, 40)), "nada")

    def test_aula_ruidosa(self):
        # Ruido constante por encima del umbral base: no debe tomarse por voz,
        # pero sí detectar a quien habla claramente más fuerte.
        d = Detector(umbral=350, espera=4)
        self.assertEqual(pasar(d, sonido(5, 700)), "nada")
        d = Detector(umbral=350, silencio=1.2)
        self.assertEqual(pasar(d, sonido(1, 700) + sonido(2, 5000) + sonido(2, 700)), "fin")
        self.assertTrue(3.0 < len(d.audio()) / FRECUENCIA < 4.0)

    def test_hablar_justo_tras_el_pitido(self):
        # Con el ambiente ya medido (lo normal), se puede empezar a hablar al instante.
        d = Detector(silencio=1.2, piso=40)
        self.assertEqual(pasar(d, sonido(2, 3000) + sonido(2, 40)), "fin")
        self.assertTrue(3.0 < len(d.audio()) / FRECUENCIA < 3.4)
        self.assertLess(d.ambiente(), 100)

    def test_discurso_largo_sin_pausas_no_se_corta(self):
        d = Detector(silencio=1.2, maximo=30)
        self.assertEqual(pasar(d, sonido(0.5, 40) + sonido(12, 3000)), "sigue")

    def test_pausa_corta_no_corta(self):
        d = Detector(silencio=1.2)
        self.assertEqual(pasar(d, sonido(0.5, 40) + sonido(1, 3000) + sonido(0.6, 40) + sonido(1, 3000)), "sigue")

    def test_duracion_maxima(self):
        d = Detector(maximo=5)
        self.assertEqual(pasar(d, sonido(0.3, 40) + sonido(8, 3000)), "fin")

    def test_wav(self):
        audio = np.concatenate(sonido(1, 1000))
        with wave.open(io.BytesIO(a_wav(audio))) as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, FRECUENCIA))
            self.assertEqual(w.getnframes(), len(audio))


class Reconocimiento(unittest.TestCase):
    """El orden y el respaldo entre motores, con motores falsos."""

    def setUp(self):
        from asistente.voz import escuchar
        self.e = escuchar
        self._motores, self._stt = dict(escuchar.MOTORES), escuchar.VOZ_STT
        escuchar.descartados.clear()
        escuchar.VOZ_STT = "groq"
        self.llamadas = []
        self.audio = np.concatenate(sonido(1, 1000))

    def tearDown(self):
        self.e.MOTORES.update(self._motores)
        self.e.VOZ_STT = self._stt
        self.e.descartados.clear()

    def _motor(self, nombre, resultado):
        def motor(audio):
            self.llamadas.append(nombre)
            if isinstance(resultado, Exception):
                raise resultado
            return resultado
        self.e.MOTORES[nombre] = motor

    def test_acceso_denegado_pasa_al_siguiente_y_no_se_reintenta(self):
        self._motor("groq", self.e.ErrorPermanente("Groq 403 Access denied"))
        self._motor("gemini", "abre firefox")
        self.assertEqual(self.e.transcribir(self.audio), "abre firefox")
        self.assertEqual(self.e.transcribir(self.audio), "abre firefox")
        self.assertEqual(self.llamadas, ["groq", "gemini", "gemini"])   # groq solo se probó una vez

    def test_fallo_pasajero_si_se_reintenta(self):
        self._motor("groq", ErrorVoz("Groq 429"))
        self._motor("gemini", "hola")
        self.e.transcribir(self.audio)
        self.e.transcribir(self.audio)
        self.assertEqual(self.llamadas, ["groq", "gemini", "groq", "gemini"])

    def test_si_todos_fallan_se_explica_por_que(self):
        for nombre in ("groq", "gemini", "local"):
            self._motor(nombre, ErrorVoz(f"{nombre} caído"))
        with self.assertRaises(ErrorVoz) as error:
            self.e.transcribir(self.audio)
        for nombre in ("groq", "gemini", "local"):
            self.assertIn(f"{nombre} caído", str(error.exception))

    def test_se_respeta_el_motor_preferido(self):
        self.e.VOZ_STT = "gemini"
        self._motor("groq", "no debería usarse")
        self._motor("gemini", "hola")
        self.e.transcribir(self.audio)
        self.assertEqual(self.llamadas, ["gemini"])


class Sintesis(unittest.TestCase):
    """edge-tts falso + un "reproductor" que guarda lo que recibe en un archivo."""

    def setUp(self):
        self.salida = HOME / "sonido.bin"
        self.salida.unlink(missing_ok=True)
        self.textos, prueba = [], self

        class Comunicacion:
            def __init__(self, texto, voz, rate="+0%"):
                prueba.textos.append((texto, voz, rate))

            async def stream(self):
                for trozo in (b"AAA", b"BBB"):
                    yield {"type": "audio", "data": trozo}
                yield {"type": "SentenceBoundary"}

        self._edge, self._flujo = sys.modules.get("edge_tts"), hablar.EN_FLUJO
        sys.modules["edge_tts"] = types.SimpleNamespace(Communicate=Comunicacion)
        escribir_bytes = f"import sys, pathlib; pathlib.Path({str(self.salida)!r}).write_bytes(sys.stdin.buffer.read())"
        hablar.EN_FLUJO = [[sys.executable, "-c", escribir_bytes]]

    def tearDown(self):
        hablar.EN_FLUJO = self._flujo
        if self._edge:
            sys.modules["edge_tts"] = self._edge
        else:
            sys.modules.pop("edge_tts", None)

    def test_el_audio_llega_al_reproductor_y_el_texto_va_limpio(self):
        self.assertTrue(hablar.Voz("edge").decir("**Listo**, abrí `~/.minecraft/mods`."))
        self.assertEqual(self.salida.read_bytes(), b"AAABBB")
        self.assertEqual(self.textos[0][0], "Listo, abrí mods.")

    def test_se_puede_interrumpir(self):
        hablar.EN_FLUJO = [[sys.executable, "-c", "import time; time.sleep(30)"]]
        self.assertFalse(hablar.Voz("edge").decir("un texto largo", parar=lambda: True))

    def test_si_falla_no_tumba_al_asistente(self):
        class Rota:
            def __init__(self, *a, **k):
                pass

            async def stream(self):
                raise OSError("sin internet")
                yield
        sys.modules["edge_tts"] = types.SimpleNamespace(Communicate=Rota)
        hablar.EN_FLUJO = [[sys.executable, "-c", "import sys; sys.stdin.buffer.read()"]]
        self.assertTrue(hablar.Voz("edge").decir("hola"))      # avisa y sigue
        hablar.EN_FLUJO = [["reproductor-que-no-existe"]]
        self.assertTrue(hablar.Voz("edge").decir("hola"))

    def test_voz_o_velocidad_invalida_se_avisa(self):
        # Un nombre de voz mal escrito no puede fallar en silencio.
        class Invalida:
            def __init__(self, *a, **k):
                raise ValueError("Invalid voice 'es-XX'.")
        sys.modules["edge_tts"] = types.SimpleNamespace(Communicate=Invalida)
        hablar.EN_FLUJO = [[sys.executable, "-c", "import sys; sys.stdin.buffer.read()"]]
        with self.assertRaises(ErrorVoz) as error:
            hablar.Voz("edge").decir("hola", estricto=True)
        self.assertIn("Invalid voice", str(error.exception))

    def test_reproductor_que_falla_se_avisa(self):
        hablar.EN_FLUJO = [[sys.executable, "-c", "import sys; sys.stdin.buffer.read(); sys.exit(2)"]]
        with self.assertRaises(ErrorVoz):
            hablar.Voz("edge").decir("hola", estricto=True)

    def test_motor_apagado_o_texto_vacio(self):
        self.assertTrue(hablar.Voz("ninguno").decir("hola"))
        self.assertTrue(hablar.Voz("edge").decir("***"))
        self.assertEqual(self.textos, [])


class MicFalso:
    def __init__(self, *audios):
        self.audios, self.tonos = list(audios), []

    def tono(self, tipo):
        self.tonos.append(tipo)

    def grabar(self, parar=lambda: False):
        return self.audios.pop(0) if self.audios else None


class VozFalsa:
    def __init__(self):
        self.dicho = []

    def decir(self, texto, parar=lambda: False):
        self.dicho.append(para_hablar(texto))
        return True

    def callar(self):
        pass


class BurbujaFalsa:
    activa = True

    def __init__(self):
        self.vistos = []

    def mostrar(self, estado, **datos):
        self.vistos.append((estado, datos))

    def ocultar(self, espera=0):
        self.vistos.append(("oculto", {"espera": espera}))

    def cerrar(self):
        self.vistos.append(("cerrada", {}))


class ChatFalso:
    def __init__(self, abierta=True):
        self.abierta, self.enviado, self.aperturas = abierta, [], 0

    def abrir(self):
        self.aperturas += 1
        self.abierta = True
        return True

    def enviar(self, **mensaje):
        self.enviado.append(mensaje)

    def cerrar(self):
        pass


class MicAusente(MicFalso):
    def grabar(self, parar=lambda: False):
        from asistente.voz import ErrorSinMicrofono
        raise ErrorSinMicrofono("no pude abrir el micrófono: [ALSA error -2]")


def sesion(guion_modelo, frases, eventos_iniciales, ui=None, teclado=True, chat=None, historial=None, mic=None):
    """Arma una sesión de voz completa con todo simulado."""
    hablar_notificar, hablar.notificar = hablar.notificar, lambda *a, **k: None
    from asistente.voz import sesion as modulo
    modulo.notificar = lambda *a, **k: None
    frases = list(frases)
    eventos = Eventos()
    for e in eventos_iniciales:
        eventos.poner(*e)
    eventos.poner("salir")
    agente = Agente(ModeloFalso(*guion_modelo), lambda t: False, usar_instantaneo=False)
    mic, voz, pantalla = mic or MicFalso(*[np.ones(100, np.int16)] * len(frases)), VozFalsa(), []

    def transcribir(audio):
        f = frases.pop(0)
        if isinstance(f, Exception):
            raise f
        return f

    s = SesionVoz(agente, mic, voz, transcribir, eventos, imprimir=pantalla.append, ui=ui, teclado=teclado,
                  chat=chat, historial=historial)
    s.ejecutar()
    hablar.notificar = hablar_notificar
    return agente, voz, mic, "\n".join(pantalla)


class Conversacion(unittest.TestCase):
    def test_hablar_y_recibir_respuesta_hablada(self):
        agente, voz, mic, pantalla = sesion([decir("Listo, ya abrí **Firefox**.")], ["abre firefox"], [("voz",)])
        self.assertEqual(agente.historial[0]["content"], "abre firefox")
        self.assertEqual(voz.dicho, ["Listo, ya abrí Firefox."])
        self.assertEqual(mic.tonos, ["inicio", "fin"])
        self.assertIn("tú (voz)", pantalla)

    def test_tambien_acepta_texto_escrito(self):
        agente, voz, mic, _ = sesion([decir("Hola.")], [], [("texto", "hola")])
        self.assertEqual(voz.dicho, ["Hola."])
        self.assertEqual(mic.tonos, [])

    def test_ruido_y_errores_no_llegan_al_modelo(self):
        for frase, aviso in (("Subtítulos realizados por la comunidad de Amara.org", "No te entendí"),
                             (ErrorVoz("Groq caído"), "Groq caído")):
            agente, voz, _, pantalla = sesion([decir("no debería hablar")], [frase], [("voz",)])
            self.assertEqual(agente.historial, [])
            self.assertEqual(voz.dicho, [])
            self.assertIn(aviso, pantalla)

    def test_toques_repetidos_cuentan_como_uno(self):
        agente, voz, mic, _ = sesion([decir("Hola.")], ["hola"], [("voz",), ("voz",), ("voz",)])
        self.assertEqual(mic.tonos, ["inicio", "fin"])
        self.assertEqual(len(voz.dicho), 1)

    def test_el_detalle_va_a_pantalla_y_no_se_lee(self):
        _, voz, _, pantalla = sesion([decir("Tienes dos mods.\n[pantalla]\nsodium.jar\nlithium.jar")],
                                     ["qué mods tengo"], [("voz",)])
        self.assertEqual(voz.dicho, ["Tienes dos mods."])
        self.assertIn("lithium.jar", pantalla)
        self.assertNotIn("[pantalla]", pantalla)

    def test_permiso_por_voz_concedido(self):
        objetivo = HOME / "voz_si.txt"
        cmd = _cmd_crear(objetivo)
        with patch.object(seguridad, "SEGURIDAD_MODO", "estricto"):
            _, voz, _, pantalla = sesion([pedir("ejecutar_comando", comando=cmd), decir("Hecho.")],
                                         ["crea el archivo", "sí, confirmo"], [("voz",)])
        self.assertTrue(objetivo.exists())
        self.assertIn("Di confirmo o cancela", voz.dicho[0])
        self.assertIn(cmd, pantalla)          # el comando exacto siempre en pantalla
        self.assertNotIn("New-Item" if ES_WINDOWS else "touch", voz.dicho[0])  # y no se deletrea por voz

    def test_permiso_por_voz_negado_o_no_entendido(self):
        with patch.object(seguridad, "SEGURIDAD_MODO", "estricto"):
            for respuestas in (["cancela"], ["eh qué", "mmm no sé qué decir"], ["[Música]", ""]):
                objetivo = HOME / "voz_no.txt"
                _, voz, _, _ = sesion([pedir("ejecutar_comando", comando=_cmd_crear(objetivo)), decir("Vale.")],
                                      ["crea el archivo", *respuestas], [("voz",)])
                self.assertFalse(objetivo.exists(), respuestas)

    def test_lo_bloqueado_sigue_bloqueado_aunque_se_confirme_por_voz(self):
        agente, voz, _, _ = sesion([pedir("ejecutar_comando", comando="rm -rf ~"), decir("No puedo hacer eso.")],
                                   ["borra todo", "confirmo"], [("voz",)])
        self.assertIn("BLOQUEADO", [m for m in agente.historial if m["role"] == "tool"][0]["content"])
        self.assertTrue(HOME.exists())
        self.assertEqual(voz.dicho, ["No puedo hacer eso."])   # ni siquiera llegó a pedir permiso

    def test_la_burbuja_sigue_la_conversacion(self):
        ui = BurbujaFalsa()
        sesion([decir("Listo, ya abrí Firefox.")], ["abre firefox"], [("voz",)], ui=ui)
        estados = [e for e, _ in ui.vistos]
        self.assertEqual(estados, ["escuchando", "pensando", "pensando", "respuesta", "oculto", "cerrada"])
        self.assertEqual(ui.vistos[2][1]["usuario"], "abre firefox")
        self.assertEqual(ui.vistos[3][1]["texto"], "Listo, ya abrí Firefox.")
        self.assertGreater(ui.vistos[4][1]["espera"], 0)

    def test_la_burbuja_avisa_si_no_oye_y_se_esconde(self):
        ui = BurbujaFalsa()
        sesion([decir("x")], ["[Música]"], [("voz",)], ui=ui)
        self.assertEqual([e for e, _ in ui.vistos][:4], ["escuchando", "pensando", "aviso", "oculto"])

    def test_el_permiso_se_ve_entero_en_la_burbuja(self):
        ui = BurbujaFalsa()
        objetivo = HOME / "voz_burbuja.txt"
        cmd = _cmd_crear(objetivo)
        with patch.object(seguridad, "SEGURIDAD_MODO", "estricto"):
            sesion([pedir("ejecutar_comando", comando=cmd), decir("Hecho.")],
                   ["crea el archivo", "confirmo"], [("voz",)], ui=ui)
        permisos = [d for e, d in ui.vistos if e == "permiso"]
        self.assertIn(cmd, permisos[0]["texto"])
        self.assertIn("Te escucho", permisos[1]["pista"])
        self.assertTrue(objetivo.exists())

    def test_sin_terminal_el_permiso_es_por_voz_aunque_se_pida_teclado(self):
        from asistente.voz import sesion as modulo
        anterior, modulo.VOZ_CONFIRMAR = modulo.VOZ_CONFIRMAR, "teclado"
        try:
            objetivo = HOME / "voz_servicio.txt"
            with patch.object(seguridad, "SEGURIDAD_MODO", "estricto"):
                sesion([pedir("ejecutar_comando", comando=_cmd_crear(objetivo)), decir("Hecho.")],
                       ["crea el archivo", "confirmo"], [("voz",)], teclado=False)
            self.assertTrue(objetivo.exists())
        finally:
            modulo.VOZ_CONFIRMAR = anterior

    def test_por_el_chat_responde_escrito_y_en_silencio(self):
        from asistente.historial import Historial
        chat, ui, h = ChatFalso(), BurbujaFalsa(), Historial(HOME / "chat1.db")
        agente, voz, mic, _ = sesion([decir("Con este comando:\n$ df -h")], [], [("chat", "cómo veo el espacio libre")],
                                     ui=ui, chat=chat, historial=h)
        self.assertEqual(voz.dicho, [])                                    # no habla
        self.assertEqual([e for e, _ in ui.vistos], ["cerrada"])           # ni saca la burbuja
        self.assertFalse(agente.modo_voz)
        self.assertEqual([(m["rol"], m["via"]) for m in h.pagina()], [("usuario", "chat"), ("asistente", "chat")])
        self.assertIn("$ df -h", h.pagina()[-1]["texto"])
        self.assertIn({"evento": "nuevos"}, chat.enviado)

    def test_lo_hablado_tambien_queda_en_el_historial(self):
        from asistente.historial import Historial
        h = Historial(HOME / "chat2.db")
        sesion([decir("Tienes dos mods.\n[pantalla]\nsodium.jar")], ["qué mods tengo"], [("voz",)], historial=h)
        mensajes = h.pagina()
        self.assertEqual([(m["rol"], m["via"]) for m in mensajes], [("usuario", "voz"), ("asistente", "voz")])
        self.assertIn("sodium.jar", mensajes[1]["texto"])
        self.assertNotIn("[pantalla]", mensajes[1]["texto"])

    def test_permiso_con_botones_del_chat(self):
        from asistente.historial import Historial
        with patch.object(seguridad, "SEGURIDAD_MODO", "estricto"):
            for respuesta, debe_existir in ((("permiso", True), True), (("permiso", False), False),
                                            (("chat", "sí, dale"), True), (("chat_cerrado", None), False)):
                objetivo = HOME / f"chat_{respuesta[0]}_{debe_existir}.txt"
                cmd = _cmd_crear(objetivo)
                chat, h = ChatFalso(), Historial(HOME / "chat3.db")
                _, voz, _, _ = sesion([pedir("ejecutar_comando", comando=cmd), decir("Hecho.")], [],
                                      [("chat", "crea el archivo"), respuesta], chat=chat, historial=h)
                self.assertEqual(objetivo.exists(), debe_existir, respuesta)
                self.assertEqual(voz.dicho, [])                                # el permiso tampoco se pide por voz
                pedido = [m for m in chat.enviado if m.get("evento") == "permiso"][0]
                self.assertIn(cmd, pedido["texto"])
                self.assertIn("Autorizaste" if debe_existir else "No autorizaste", [m["texto"] for m in h.pagina() if m["rol"] == "aviso"][-1])

    def test_sin_microfono_ofrece_el_chat_en_vez_de_un_error_tecnico(self):
        chat, ui = ChatFalso(abierta=False), BurbujaFalsa()
        agente, voz, _, pantalla = sesion([decir("x")], [], [("voz",)], ui=ui, chat=chat, mic=MicAusente())
        self.assertEqual(chat.aperturas, 1)
        aviso = [d["texto"] for e, d in ui.vistos if e == "aviso"][0]
        self.assertIn("No encuentro un micrófono", aviso)
        self.assertNotIn("ALSA", aviso)                                    # el detalle técnico va al registro
        self.assertIn("ALSA", pantalla)
        self.assertEqual(agente.historial, [])

    def test_atajo_del_chat_lo_abre(self):
        chat = ChatFalso(abierta=False)
        sesion([decir("x")], [], [("abrir_chat",)], chat=chat)
        self.assertEqual(chat.aperturas, 1)

    def test_instrucciones_de_voz_solo_en_modo_voz(self):
        self.assertNotIn("Modo voz activo", instrucciones())
        self.assertIn("Modo voz activo", instrucciones(modo_voz=True))


if __name__ == "__main__":
    unittest.main()
