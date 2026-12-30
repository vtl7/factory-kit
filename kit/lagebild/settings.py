"""Einstellungen des Lagebilds."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace
import fabrik_lib as lib

# Vor dem Ordner kit/, sonst gälte 'auswertung' als leeres Paket.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'auswertung'))
from auswertung import WORTHWHILE_JOBS  # noqa: E402

DEFAULTS = {'port': 8737, 'sitzungen_s': 10, 'github_s': 60, 'sitzungen_alt_s': 60,
            'github_alt_s': 300, 'github_verfall_s': 3600, 'offen_s': 90,
            'leerlauf_min': 30, 'nachsehen_s': 7200, 'abfrage_s': 5, 'zeitlimit_s': 30,
            'auswertung_s': 3600, 'auswertung_auftraege': WORTHWHILE_JOBS,
            'stapel_liegt_tage': 14, 'konzept_liegt_tage': 30, 'idee_liegt_tage': 30}


def load():
    path = Path(os.environ.get('FABRIK_LAGEBILD_FILE') or Path.home() / '.config/fabrik/lagebild.yml')
    data = lib.load_yaml(path.read_text(encoding='utf-8')) if path.is_file() else {}
    if not isinstance(data, dict):
        raise lib.FabrikError('Lagebild-Einstellungen müssen eine Zuordnung sein.')
    for key, value in data.items():
        if key not in DEFAULTS:
            raise lib.FabrikError('Unbekannte Lagebild-Einstellung: ' + str(key))
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            raise lib.FabrikError('Lagebild-Einstellung ' + key + ' muss eine positive Zahl sein.')
    port = data.get('port', DEFAULTS['port'])
    if not isinstance(port, int) or port > 65535:
        raise lib.FabrikError('Lagebild-Einstellung port muss eine ganze Zahl bis 65535 sein.')
    return SimpleNamespace(**{**DEFAULTS, **data})
