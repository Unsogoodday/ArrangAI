"""ArrangAI: explainable score reduction for classical-guitar ensembles."""

from .analyze import analyze_voices
from .arrange import arrange_for_guitars
from .commands import apply_command, parse_command
from .ir import arrangement_ir, build_ir
from .musicxml import load_score, write_musicxml
from .validation import validate_arrangement

__all__ = [
    "analyze_voices",
    "arrange_for_guitars",
    "apply_command",
    "parse_command",
    "arrangement_ir",
    "build_ir",
    "load_score",
    "validate_arrangement",
    "write_musicxml",
]

__version__ = "0.2.0"
