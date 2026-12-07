from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def mixed_pdb() -> str:
    """Chain A: 3 residues (LYS CA has altlocs A/B), a HEM, an SO4, 3 waters. Chain C: 2-nt DNA."""
    return (FIXTURES / "mixed.pdb").read_text()
