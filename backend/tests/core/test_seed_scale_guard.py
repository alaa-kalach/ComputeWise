"""The scale seed must never touch the shared or the test database (scale test plan, Person 1)."""

import pytest

from scripts.seed_scale import UnsafeDatabase, check_scale_url

SHARED = "postgresql://postgres.abc:pw@pooler.supabase.com:5432/postgres"
TEST = "postgresql://postgres@localhost:5432/computewise_test"
SCALE = "postgresql://postgres@localhost:5432/computewise_scale"


def test_separate_scale_database_is_accepted():
    assert check_scale_url(SCALE, SHARED, TEST) == SCALE


@pytest.mark.parametrize("scale", [None, "", "   "])
def test_missing_scale_url_is_refused(scale):
    with pytest.raises(UnsafeDatabase, match="not set"):
        check_scale_url(scale, SHARED, TEST)


def test_shared_database_is_refused_even_with_another_driver_prefix():
    with pytest.raises(UnsafeDatabase, match="shared"):
        check_scale_url(SHARED.replace("postgresql://", "postgresql+psycopg://") + "/", SHARED, TEST)


def test_test_database_is_refused():
    with pytest.raises(UnsafeDatabase, match="TEST_DATABASE_URL"):
        check_scale_url(" " + TEST + " ", SHARED, TEST)


def test_no_shared_or_test_url_set_is_fine():
    assert check_scale_url(SCALE, None, None) == SCALE
