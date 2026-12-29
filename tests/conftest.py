import pytest


@pytest.fixture(autouse=True)
def fresh_routers():
    """Routers belong to one dispatcher at a time; free them so every test can build its own bot."""
    from app.handlers import leftovers
    from app.handlers import admin, download, inline, music, start
    for module in (admin, start, inline, download, music):
        module.router._parent_router = None
    leftovers._parent_router = None
