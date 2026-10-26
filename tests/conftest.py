import pytest

from qf import Data, DataStore


@pytest.fixture(scope="session")
def store() -> DataStore:
    s = DataStore()
    if not s.exists("calendar"):
        pytest.skip("no qf store - run: python -m qf.data.importers.quant_stock_selection")
    return s


@pytest.fixture(scope="session")
def data(store) -> Data:
    return Data(store)


@pytest.fixture(scope="session")
def engine_data(store) -> Data:
    return Data(store, engine=True)


@pytest.fixture(scope="session")
def apple(data) -> str:
    sec = data.table("securities")
    return sec.loc[sec["ticker"] == "AAPL", "sid"].item()
