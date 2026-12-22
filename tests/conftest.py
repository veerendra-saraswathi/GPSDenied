import pytest

from gpsdenied.simulate import SimConfig, simulate


@pytest.fixture(scope="session")
def flight():
    """One 60 s flight over a small map, shared by the tests that only read it."""
    return simulate(SimConfig(seed=11, duration_s=60, map_size_m=4000))
