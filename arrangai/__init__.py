"""ArrangAI: explainable score reduction for classical-guitar ensembles."""

from .analyze import analyze_voices
from .arrange import arrange_for_guitars
from .musicxml import load_score, write_musicxml

__all__ = [
    "analyze_voices",
    "arrange_for_guitars",
    "load_score",
    "write_musicxml",
]

__version__ = "0.1.0"

