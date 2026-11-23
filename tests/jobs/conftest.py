"""流水线测试的夹具。假的"世界"在 pipeline_world.py。"""
import pytest
from pipeline_world import World, make_deps


@pytest.fixture
def world():
    return World()


@pytest.fixture
def deps(world, connect):
    return make_deps(world, connect)
