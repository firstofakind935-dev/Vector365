"""Shared helpers: the real minimap screenshot from the brainstorming session, plus
synthetic red aircraft icons painted onto it (we don't have a capture with other
aircraft yet)."""
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
RED = (225, 45, 45)


@pytest.fixture(scope="session")
def minimap() -> np.ndarray:
    return np.asarray(Image.open(FIXTURES / "minimap_sample.png").convert("RGB")).copy()


def paint_plane(img: np.ndarray, x: int, y: int, size: int = 4, color=RED) -> None:
    """A small plus-shaped 'aircraft' centred on (x, y), about the size of the in-game icon."""
    img[y - 1:y + 2, x - size:x + size + 1] = color
    img[y - size:y + size + 1, x - 1:x + 2] = color
