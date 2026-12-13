from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vector365.relay.auth import TokenSigner, access_from_member, auth_router, identity_from_member, role_from_member
from vector365.relay.config import Settings
from vector365.relay.identity import Identity
from vector365.shared.roles import Role

SETTINGS = Settings(
    session_secret="test-secret", public_url="https://relay.example", discord_client_id="cid",
    discord_client_secret="csecret", discord_guild_id="g1", controller_role_ids=frozenset({"r-ctl"}),
    supervisor_role_ids=frozenset({"r-sup"}), observer_role_ids=frozenset(), bot_token="", fp_channel_id="", dev_auth=False,
)
MEMBER = {"nick": "Tom (TWR)", "roles": ["r-ctl", "other"],
          "user": {"id": "42", "username": "tomtwr", "global_name": "Tom"}}


class Clock:
    t = 1_000_000.0

    def __call__(self):
        return self.t


# --- tokens -----------------------------------------------------------------

def test_token_round_trip():
    clock = Clock()
    signer = TokenSigner("s", clock=clock)
    ident = Identity("42", "Tom", "tomtwr", Role.CONTROLLER)
    assert signer.verify(signer.sign(ident)) == ident


def test_tampered_or_foreign_token_rejected():
    signer = TokenSigner("s")
    token = signer.sign(Identity("42", "Tom", "tomtwr", Role.CONTROLLER))
    body, sig = token.split(".")
    assert signer.verify(body + "." + sig[:-2] + "AA") is None
    assert TokenSigner("other-secret").verify(token) is None
    assert signer.verify("garbage") is None


def test_token_expires_after_seven_days():
    clock = Clock()
    signer = TokenSigner("s", clock=clock)
    token = signer.sign(Identity("42", "Tom", "tomtwr", Role.OBSERVER))
    clock.t += 7 * 86400 + 1
    assert signer.verify(token) is None


def test_state_round_trip_and_tamper():
    signer = TokenSigner("s")
    state = signer.sign_state(51234)
    assert signer.verify_state(state) == 51234
    assert signer.verify_state(state + "x") is None


# --- role mapping -----------------------------------------------------------

@pytest.mark.parametrize("roles,expected", [
    (["r-ctl"], Role.CONTROLLER),
    (["r-ctl", "r-sup"], Role.SUPERVISOR),
    ([], Role.OBSERVER),
])
def test_role_from_member(roles, expected):
    assert role_from_member({"roles": roles}, SETTINGS) is expected


def test_identity_prefers_server_nickname():
    ident = identity_from_member(MEMBER, Role.CONTROLLER)
    assert ident == Identity("42", "Tom (TWR)", "tomtwr", Role.CONTROLLER)
    no_nick = {**MEMBER, "nick": None}
    assert identity_from_member(no_nick, Role.CONTROLLER).display_name == "Tom"


# --- login routes -----------------------------------------------------------

class FakeDiscord:
    def __init__(self, member):
        self.member = member
        self.exchanged = []

    async def exchange_code(self, code, redirect_uri):
        self.exchanged.append((code, redirect_uri))
        return "user-access-token"

    async def member_via_user(self, access_token, guild_id):
        assert (access_token, guild_id) == ("user-access-token", "g1")
        return self.member

    async def member_via_bot(self, guild_id, user_id):
        return self.member


def client_for(member, settings=SETTINGS):
    signer = TokenSigner(settings.session_secret)
    app = FastAPI()
    discord = FakeDiscord(member)
    app.include_router(auth_router(settings, signer, discord))
    return TestClient(app), signer, discord


def test_login_redirects_to_discord_with_state():
    client, signer, _ = client_for(MEMBER)
    resp = client.get("/auth/login", params={"port": 51234}, follow_redirects=False)
    assert resp.status_code == 307
    url = urlparse(resp.headers["location"])
    q = parse_qs(url.query)
    assert url.netloc == "discord.com"
    assert q["client_id"] == ["cid"]
    assert q["scope"] == ["identify guilds.members.read"]
    assert q["redirect_uri"] == ["https://relay.example/auth/callback"]
    assert signer.verify_state(q["state"][0]) == 51234


def test_callback_hands_token_to_local_app():
    client, signer, discord = client_for(MEMBER)
    state = signer.sign_state(51234)
    resp = client.get("/auth/callback", params={"code": "abc", "state": state}, follow_redirects=False)
    assert resp.status_code == 307
    url = urlparse(resp.headers["location"])
    assert (url.scheme, url.netloc, url.path) == ("http", "127.0.0.1:51234", "/callback")
    ident = signer.verify(parse_qs(url.query)["token"][0])
    assert ident == Identity("42", "Tom (TWR)", "tomtwr", Role.CONTROLLER)
    assert discord.exchanged == [("abc", "https://relay.example/auth/callback")]


def test_callback_bad_state():
    client, _, _ = client_for(MEMBER)
    resp = client.get("/auth/callback", params={"code": "abc", "state": "forged"}, follow_redirects=False)
    assert resp.status_code == 400


def test_callback_not_in_server():
    client, signer, _ = client_for(None)
    resp = client.get("/auth/callback", params={"code": "abc", "state": signer.sign_state(5000)},
                      follow_redirects=False)
    assert resp.status_code == 403
    assert "server" in resp.text


def test_dev_token_only_when_enabled():
    client, _, _ = client_for(MEMBER)
    assert client.get("/auth/dev-token", params={"discord_id": "1", "name": "A", "role": "controller"}).status_code == 404
    dev = Settings(**{**SETTINGS.__dict__, "dev_auth": True})
    client, signer, _ = client_for(MEMBER, dev)
    resp = client.get("/auth/dev-token", params={"discord_id": "1", "name": "A", "role": "supervisor"})
    assert signer.verify(resp.json()["token"]) == Identity("1", "A", "A", Role.SUPERVISOR)


def test_env_file_fills_gaps_but_never_overrides(tmp_path):
    from vector365.relay.config import load_env_file
    f = tmp_path / "relay.env"
    f.write_text('# comment\n\nDISCORD_GUILD_ID = 123\nDISCORD_SUPERVISOR_ROLE_IDS="1,2, 3"\n'
                 'DISCORD_BOT_TOKEN=from-file\nnot a setting\n', encoding="utf-8")
    env = {"DISCORD_BOT_TOKEN": "real-env"}
    assert load_env_file(f, env)
    assert env == {"DISCORD_GUILD_ID": "123", "DISCORD_SUPERVISOR_ROLE_IDS": "1,2, 3",
                   "DISCORD_BOT_TOKEN": "real-env"}
    assert Settings.from_env(env | {"RELAY_DEV_AUTH": "1"}).supervisor_role_ids == {"1", "2", "3"}
    assert not load_env_file(tmp_path / "missing.env", env)


# --- ATC / supervisor / observer roles ---------------------------------------

STRICT = Settings(**{**SETTINGS.__dict__, "supervisor_role_ids": frozenset({"r-sup", "r-sup2"}),
                     "observer_role_ids": frozenset({"r-obs"})})


@pytest.mark.parametrize("roles,expected", [
    (["r-sup2", "r-ctl"], (Role.SUPERVISOR, True)),    # any sup role, plus ATC: may control
    (["r-sup"], (Role.SUPERVISOR, False)),             # sup without ATC: no stations
    (["r-ctl"], (Role.CONTROLLER, True)),
    (["r-obs"], (Role.OBSERVER, False)),
    (["other"], None),                                 # no vector365 role: no login
])
def test_access_from_member(roles, expected):
    assert access_from_member({"roles": roles}, STRICT) == expected


def test_without_observer_roles_any_member_observes():
    assert access_from_member({"roles": ["other"]}, SETTINGS) == (Role.OBSERVER, False)


def test_callback_refuses_member_without_a_role():
    signer = TokenSigner("s")
    app = FastAPI()
    app.include_router(auth_router(STRICT, signer, FakeDiscord({**MEMBER, "roles": ["other"]})))
    resp = TestClient(app).get("/auth/callback", params={"code": "c", "state": signer.sign_state(51234)},
                               follow_redirects=False)
    assert resp.status_code == 403 and "No access" in resp.text


def test_token_keeps_can_control():
    signer = TokenSigner("s")
    ident = Identity("1", "Sam", "sam", Role.SUPERVISOR, can_control=False)
    assert signer.verify(signer.sign(ident)) == ident
