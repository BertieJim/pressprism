"""Configuration: API keys and LLM provider endpoints.

Keys are read from the environment first, then from a key file in the
project root (default: keeees.ke, one KEY=value per line).
"""

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
KEY_FILE = PROJECT_ROOT / "keeees.ke"
DATA_DIR = PROJECT_ROOT / "data"
OUTPUT_DIR = PROJECT_ROOT / "output"
SOURCES_FILE = DATA_DIR / "sources.json"


def _load_key_file() -> dict:
    keys = {}
    if KEY_FILE.exists():
        for line in KEY_FILE.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                keys[k.strip()] = v.strip()
    return keys


@dataclass
class Provider:
    name: str
    base_url: str
    model: str
    api_key: str


def get_providers() -> list:
    """Return available LLM providers, cheapest/preferred first."""
    keys = _load_key_file()

    def key(name):
        return os.environ.get(name) or keys.get(name, "")

    providers = []
    factlab_key = key("FACTLAB_API_KEY")
    if factlab_key:
        providers.append(Provider(
            name="factlab",
            base_url=os.environ.get(
                "FACTLAB_BASE_URL", "https://gpt.fact-lab.work/v1"),
            model=os.environ.get("FACTLAB_MODEL", "deepseek-v4-flash"),
            api_key=factlab_key,
        ))
    if key("MINIMAX_API_KEY"):
        providers.append(Provider(
            name="minimax",
            base_url=os.environ.get(
                "MINIMAX_BASE_URL", "https://studyhuyu.com/llm/v1"),
            model=os.environ.get("MINIMAX_MODEL", "minimax-m3"),
            api_key=key("MINIMAX_API_KEY"),
        ))
    return providers
