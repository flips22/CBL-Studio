from cblstudio.config import SHARE_REPO, load_settings


def test_environment_overrides_only_when_set(tmp_path, monkeypatch):
    cfg = tmp_path / "cblstudio.toml"
    cfg.write_text('[mylar]\nurl = "http://file:8090/"\napi_key = "filekey"\n[github]\ntoken = "filetoken"\n',
                   encoding="utf-8")
    # compose.yaml passes these through empty when you haven't set them: the file wins.
    for name in ("GITHUB_TOKEN", "CBLSTUDIO_MYLAR_URL", "CBLSTUDIO_MYLAR_API_KEY"):
        monkeypatch.setenv(name, "")
    s = load_settings(cfg)
    assert (s.github_token, s.mylar_url, s.mylar_api_key) == ("filetoken", "http://file:8090/", "filekey")
    assert s.github_repo == SHARE_REPO and s.github_api == "https://api.github.com"

    monkeypatch.setenv("GITHUB_TOKEN", " envtoken ")
    monkeypatch.setenv("CBLSTUDIO_MYLAR_URL", "http://host.docker.internal:8090/")
    s = load_settings(cfg)
    assert (s.github_token, s.mylar_url) == ("envtoken", "http://host.docker.internal:8090/")


def test_localcv_folder_from_the_environment(tmp_path, monkeypatch):
    from pathlib import Path

    cfg = tmp_path / "cblstudio.toml"
    cfg.write_text('localcv_path = "localcv.db"\nlearned_path = "learned.db"\n', encoding="utf-8")
    monkeypatch.setenv("CBLSTUDIO_LOCALCV_PATH", "")
    s = load_settings(cfg)
    assert s.localcv_path == tmp_path / "localcv.db" and s.resolved_index_path == tmp_path / "cblstudio-index.db"

    # A ComicVine folder mapped in (Docker): the indexes and releases.db go with it, your files stay.
    monkeypatch.setenv("CBLSTUDIO_LOCALCV_PATH", "/comicvine/localcv.db")
    s = load_settings(cfg)
    assert s.localcv_path == Path("/comicvine/localcv.db")
    assert s.resolved_index_path == Path("/comicvine/cblstudio-index.db")
    assert s.resolved_releases_path == Path("/comicvine/releases.db")
    assert s.learned_path == tmp_path / "learned.db"
    assert s.resolved_page_cache_path == tmp_path / "cblstudio-pages.db"


def test_save_publisher_blacklist_keeps_the_rest_of_the_file(tmp_path):
    from cblstudio.config import save_publisher_blacklist

    cfg = tmp_path / "cblstudio.toml"
    cfg.write_text('# my settings\nlocalcv_path = "x.db"\n\n[matching]\n# never suggested\n'
                   'publisher_blacklist = [\n    "Panini Comics", "Abril",  # foreign\n    "Marvel UK/Panini UK",\n]\n'
                   'publisher_preferred = ["Marvel"]\n\n[mylar]\nurl = "http://m/"\n', encoding="utf-8")
    s = load_settings(cfg)
    save_publisher_blacklist(s, ["Abril", "Panini Comics", "Panini España", 'Odd "Quote" ] Co', "abril", " "])
    text = cfg.read_text(encoding="utf-8")
    assert text.startswith("# my settings\n") and "# never suggested" in text and 'url = "http://m/"' in text
    again = load_settings(cfg)
    assert again.matching.publisher_blacklist == ["Abril", "abril", 'Odd "Quote" ] Co', "Panini Comics",
                                                  "Panini España"]
    assert again.matching.publisher_preferred == ["Marvel"] and again.mylar_url == "http://m/"
    assert s.matching.publisher_blacklist == again.matching.publisher_blacklist  # used straight away


def test_save_publisher_blacklist_without_one_yet(tmp_path):
    from cblstudio.config import save_publisher_blacklist

    cfg = tmp_path / "cblstudio.toml"
    cfg.write_text('[mylar]\nurl = "http://m/"\n', encoding="utf-8")
    s = load_settings(cfg)
    save_publisher_blacklist(s, ["Panini Comics"])
    assert load_settings(cfg).matching.publisher_blacklist == ["Panini Comics"]
    save_publisher_blacklist(s, [])
    assert load_settings(cfg).matching.publisher_blacklist == [] and load_settings(cfg).mylar_url == "http://m/"

    cfg.write_text('[matching]\nok_threshold = 80\n', encoding="utf-8")
    s = load_settings(cfg)
    save_publisher_blacklist(s, ["Abril"])
    assert load_settings(cfg).matching.publisher_blacklist == ["Abril"]
