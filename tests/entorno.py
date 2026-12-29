"""Entorno compartido de las pruebas: una carpeta personal falsa y temporal,
para que ninguna prueba toque tu home real."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

TMP = tempfile.mkdtemp(prefix="apolo-test-")
os.environ["HOME"] = TMP
os.environ["USERPROFILE"] = TMP
os.environ["XDG_DATA_HOME"] = str(Path(TMP) / "datos")
os.environ["LOCALAPPDATA"] = str(Path(TMP) / "datos")
os.environ["APPDATA"] = str(Path(TMP) / "roaming")
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
os.environ["GEMINI_API_KEY"] = "clave-falsa-de-prueba"
