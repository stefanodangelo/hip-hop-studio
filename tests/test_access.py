from fastapi.testclient import TestClient

from hiphop_studio.access import lan_address, new_token
from hiphop_studio.api import create_app
from hiphop_studio.config import Settings


def phone(app):
    return TestClient(app, client=("192.168.1.50", 5000), follow_redirects=False)


def test_the_pc_itself_needs_no_token(settings, ace_engine):
    app = create_app(
        Settings(**{**settings.__dict__, "access_token": "s3cret"}),
        {"acestep-api": ace_engine},
        processes={},
        web_dir=settings.data_dir / "no-web",
    )
    with TestClient(app) as pc:
        assert pc.get("/health").status_code == 200


def test_a_phone_is_locked_out_until_it_opens_the_token_link(settings, ace_engine):
    app = create_app(
        Settings(**{**settings.__dict__, "access_token": "s3cret"}),
        {"acestep-api": ace_engine},
        processes={},
        web_dir=settings.data_dir / "no-web",
    )
    with phone(app) as c:
        assert c.get("/health").status_code == 401
        assert c.get("/").status_code == 401
        assert c.get("/health", params={"token": "wrong"}).status_code == 401
        r = c.get("/health", params={"token": "s3cret"})
        assert r.status_code == 303 and r.headers["location"] == "/health"
        assert "hhs_token=s3cret" in r.headers["set-cookie"]
        assert c.get("/health").status_code == 200  # the cookie now unlocks it
        assert c.get("/health", headers={"x-hhs-token": "s3cret"}).status_code == 200


def test_without_a_token_setting_nothing_is_guarded(settings, ace_engine):
    app = create_app(
        settings, {"acestep-api": ace_engine}, processes={}, web_dir=settings.data_dir / "no-web"
    )
    with phone(app) as c:
        assert c.get("/health").status_code == 200


def test_tokens_are_random_and_the_lan_address_is_not_loopback():
    assert new_token() != new_token() and len(new_token()) >= 12
    ip = lan_address()
    assert ip is None or not ip.startswith("127.")
