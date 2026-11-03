from .ai import Ai
from .cards import Cards
from .classic import Classic
from .system import System

LAYOUTS = {
    "cards": Cards,
    "classic": Classic,
    "ai": Ai,
    "system": System,
}
