"""A rerun of an update a check stopped asks the source nothing again (quantlab/data/providers/answers.py, 2026-12-15:
each rerun used to fetch everything again, 15 minutes on the whole market)."""
from datetime import date

import pytest
from test_judge_first import _run, _sid, _stopped, loaded  # noqa: F401  (loaded is a fixture)

from quantlab.data.providers import answers
from quantlab.data.quality import MemoryReviews
from quantlab.testing import cases as K

DAY = date(2022, 6, 6)


@pytest.mark.slow
def test_a_rerun_after_a_stop_reuses_the_answers_and_a_commit_drops_them(loaded, settings):  # noqa: F811
    got, fake, symbol = loaded
    fake.splits.loc[fake.splits["sid"] == K.SPLIT_4_FOR_1, "ratio"] = 10.0       # stops the update until judged
    _stopped(got, fake, DAY, settings, reuse=True)
    asked = len(fake.calls)
    _stopped(got, fake, DAY, settings, reuse=True)
    assert len(fake.calls) == asked                                              # nothing asked again
    reviews = MemoryReviews()
    reviews.set("split", _sid(got, symbol), date(2022, 6, 1), "real")
    _run(got, fake, DAY, settings, reviews=reviews, reuse=True)
    assert len(fake.calls) == asked
    assert not (got.root / answers.ROOT / str(DAY)).exists()                     # committed: nothing left to reuse
