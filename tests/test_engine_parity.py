"""Bravo's engines must stay identical to QuantFlux's, apart from the listed edits."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import sync_engines  # noqa: E402


@pytest.mark.skipif(not sync_engines.QUANTFLUX.exists(), reason="QuantFlux repo not on this machine")
def test_engines_match_quantflux():
    assert sync_engines.out_of_date() == []
