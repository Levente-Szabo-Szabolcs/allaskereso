"""Személyes beállítások (config.toml, nincs a gitben)."""
import re
import tomllib
from pathlib import Path

ALAP_UT = Path(__file__).resolve().parent.parent / "config.toml"


class ConfigHiba(Exception):
    pass


def kapcsolat(ut=None):
    """A User-Agentbe kerülő kapcsolati e-mail cím."""
    try:
        with open(ut or ALAP_UT, "rb") as f:
            cim = tomllib.load(f).get("halozat", {}).get("kapcsolat", "")
    except FileNotFoundError:
        raise ConfigHiba("nincs config.toml (minta: config.example.toml)") from None
    except (OSError, ValueError, AttributeError):
        raise ConfigHiba("hibás config.toml") from None
    if not isinstance(cim, str) or not re.fullmatch(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", cim, re.A):
        raise ConfigHiba("hiányzó vagy hibás kapcsolati e-mail cím a config.toml-ban")
    return cim
