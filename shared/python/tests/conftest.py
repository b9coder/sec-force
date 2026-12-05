import pytest

pytest_plugins = ["secforce_shared.testing"]


@pytest.fixture()
def db(admin_db):
    return admin_db
