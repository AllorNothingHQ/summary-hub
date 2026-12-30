"""Tries that arrive together cannot all pass the sign-in limit (AoN Sign-In S-RATE-5), and a request that ends without
an answer about the password or code does not use up a try."""

from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote_plus

from fastapi.testclient import TestClient

from summary_hub import auth as auth_module
from summary_hub.aon_signin import PendingFullError
from test_p5 import LAN, PW as PASSWORD, SAME, new_code
from test_signin2_web import WRONG_CODE, app, enrol, logged_in, login  # noqa: F401 (app, logged_in: fixtures)


def ready(app, path: str = "/login", like: TestClient | None = None) -> TestClient:
    """A new browser, with the cookies of `like`. A server error comes back as a 500, as for a real browser."""
    c = TestClient(app, client=LAN, headers=SAME, follow_redirects=False, raise_server_exceptions=False)
    if like is not None:
        c.cookies.update(like.cookies)
    return c


def two(app):
    return app.state.auth.two


def unclaim(app) -> str:
    """The app starts without a password. Returns the setup code that is waiting."""
    return new_code(app)


def first_login(c, code: str, password: str = "another good horse battery"):
    return c.post("/setup", data={"code": code, "password": password, "password2": password})


def security_on(c, password: str):
    return c.post("/settings/security/on", data={"password": password})


def security_off(c, code: str):
    return c.post("/settings/security/off", data={"password": PASSWORD, "code": code})


def change(c, current: str, new: str):
    return c.post("/password", data={"old": current, "new": new, "new2": new})


N = 30
WRONG = re.compile(r"wrong user(name)? or password|wrong setup code|setup code is wrong|the (current )?password is wrong|"
                   r"that code is not right", re.I)
TOO_MANY = re.compile(r"too many (failed )?(tries|attempts)", re.I)
NEW_PASSWORD = "another good horse battery"


def shown(r) -> str:
    """The page, and the message a redirect carries in its address."""
    return unquote_plus(r.headers.get("location", "")) + r.text


def together(send, browsers):
    """One request from every browser at the same moment. Returns the answers."""
    gate = threading.Barrier(len(browsers))

    def one(c):
        gate.wait(60)
        return send(c)

    with ThreadPoolExecutor(len(browsers)) as pool:
        return list(pool.map(one, browsers))


def check_burst(answers, busy: str = "") -> None:
    texts = [shown(r) for r in answers]
    wrong = sum(bool(WRONG.search(t)) for t in texts)
    refused = sum(bool(TOO_MANY.search(t)) for t in texts)
    waiting = sum(busy in t for t in texts) if busy else 0
    assert wrong <= 10, f"{wrong} of {len(answers)} tries were checked"
    assert wrong + refused + waiting == len(answers), sorted({r.status_code for r in answers})


# ---------------------------------------------------------------- 30 at once
def test_wrong_passwords_at_once(app, logged_in):
    check_burst(together(lambda c: login(c, "not the password"), [ready(app) for _ in range(N)]))
    assert TOO_MANY.search(shown(login(ready(app))))              # then even the right one waits


def test_wrong_setup_codes_at_once(app):
    unclaim(app)
    check_burst(together(lambda c: first_login(c, "AAAA-AAAA-AAAA-AAAA"), [ready(app, "/setup") for _ in range(N)]),
                busy="another first login is running")


def test_wrong_passwords_for_a_security_change_at_once(app, logged_in):
    check_burst(together(lambda c: security_on(c, "not the password"), [ready(app, like=logged_in) for _ in range(N)]))


def test_wrong_codes_for_a_security_change_at_once(app, logged_in):
    enrol(logged_in)
    check_burst(together(lambda c: security_off(c, WRONG_CODE), [ready(app, like=logged_in) for _ in range(N)]))
    assert two(app).security.is_on()


def test_wrong_current_passwords_at_once(app, logged_in):
    check_burst(together(lambda c: change(c, "not the password", NEW_PASSWORD), [ready(app, like=logged_in) for _ in range(N)]))


# ---------------------------------------------------------------- no answer, no try used up
def test_a_right_password_asked_again_uses_no_try(app, logged_in):
    for _ in range(12):
        assert security_on(logged_in, PASSWORD).status_code == 200


def test_a_refused_first_password_uses_no_try(app):
    code = unclaim(app)
    c = ready(app, "/setup")
    for _ in range(12):
        r = first_login(c, code, "short")
        assert not TOO_MANY.search(shown(r)) and not WRONG.search(shown(r))
    assert first_login(c, code, NEW_PASSWORD).headers["location"].partition("?")[0] == "/"


def test_a_refused_new_password_uses_no_try(app, logged_in):
    for _ in range(12):
        r = change(logged_in, PASSWORD, "short")
        assert not TOO_MANY.search(shown(r)) and not WRONG.search(shown(r))
    change(logged_in, PASSWORD, NEW_PASSWORD)
    assert login(ready(app), NEW_PASSWORD).headers["location"].partition("?")[0] == "/"


def test_no_room_for_another_second_step_uses_no_try(app, logged_in, monkeypatch):
    enrol(logged_in)

    def full(user):
        raise PendingFullError("too many sign-ins are waiting")

    with monkeypatch.context() as m:
        m.setattr(two(app).steps, "begin", full)
        for _ in range(12):
            assert login(ready(app)).status_code == 503
    assert login(ready(app)).headers["location"].startswith("/login/code")


def test_a_fault_during_the_check_uses_no_try(app, logged_in, monkeypatch):
    def broken(*_):
        raise RuntimeError("storage fault")

    with monkeypatch.context() as m:
        m.setattr(auth_module, "verify", broken)
        for _ in range(12):
            assert login(ready(app)).status_code == 500
            assert security_on(ready(app, like=logged_in), PASSWORD).status_code == 500
    assert login(ready(app)).headers["location"].partition("?")[0] == "/"


def test_a_right_password_with_the_second_step_on_stays_counted(app, logged_in):
    """S-2FA-5: only the right code clears the count, so the password does not buy endless guesses."""
    enrol(logged_in)
    for _ in range(10):
        assert login(ready(app)).headers["location"].startswith("/login/code")
    assert TOO_MANY.search(shown(login(ready(app))))
