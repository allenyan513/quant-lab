"""Fixtures for the pipeline tests. The fake "world" is in pipeline_world.py."""
import pytest
from pipeline_world import World, make_deps


@pytest.fixture
def world():
    return World()


@pytest.fixture
def deps(world, settings):
    return make_deps(world, settings)
