from cblstudio.config import load_settings
from cblstudio.core.auth import Throttle, is_local, login_token, password_ok, refuse_reason, session_secret


def test_local_hosts():
    assert is_local("127.0.0.1") and is_local("localhost") and is_local("::1") and is_local("[::1]")
    assert not is_local("0.0.0.0") and not is_local("192.168.1.20")


def test_refuses_the_network_without_a_password():
    assert refuse_reason("127.0.0.1", "", False) == ""
    assert "CBLSTUDIO_PASSWORD" in refuse_reason("0.0.0.0", "", False)
    assert refuse_reason("0.0.0.0", "pw", False) == ""
    assert refuse_reason("0.0.0.0", "", True) == ""


def test_session_secret_is_kept(tmp_path):
    path = tmp_path / "sub" / "cblstudio-session.key"
    first = session_secret(path)
    assert len(first) == 64 and session_secret(path) == first


def test_login_token_changes_with_the_password():
    assert login_token("a", "s") == login_token("a", "s") != login_token("b", "s")
    assert password_ok("pw", "pw") and not password_ok("pw ", "pw")


def test_throttle_slows_guessing_from_one_address():
    now = [0.0]
    t = Throttle(free=3, max_wait=60, forget_after=900, clock=lambda: now[0])
    for _ in range(3):
        assert t.wait("a") == 0
        t.failed("a")
    assert t.wait("a") == 1  # 4th try waits 1s, then 2s, 4s ...
    assert t.wait("b") == 0  # other addresses aren't held up
    now[0] = 1.0
    t.failed("a")
    assert t.wait("a") == 2
    for _ in range(10):
        t.failed("a")
    assert t.wait("a") == 60  # never more than max_wait
    now[0] = 2000.0  # long quiet: forgotten
    assert t.wait("a") == 0
    t.failed("a"); t.succeeded("a")
    assert t.wait("a") == 0


def test_password_from_file_or_environment(tmp_path, monkeypatch):
    cfg = tmp_path / "cblstudio.toml"
    cfg.write_text('[gui]\npassword = "from file"\n', encoding="utf-8")
    monkeypatch.setenv("CBLSTUDIO_PASSWORD", "")
    assert load_settings(cfg).password == "from file"
    monkeypatch.setenv("CBLSTUDIO_PASSWORD", "from env")
    assert load_settings(cfg).password == "from env"
