"""Telling whether the indexes still match localcv.db (after copying in a new one)."""

import os

from cblstudio.core import credits as cr
from cblstudio.core.localcv import LocalCV, source_changed


def test_source_changed(tmp_path):
    f = tmp_path / "localcv.db"
    f.write_bytes(b"x" * 10)
    st = f.stat()
    meta = {"source_mtime": str(st.st_mtime), "source_size": str(st.st_size)}
    assert not source_changed(meta, f)
    assert source_changed({**meta, "source_size": "11"}, f)
    assert not source_changed({"source_mtime": str(st.st_mtime)}, f)  # built before sizes were recorded
    os.utime(f, (st.st_atime, st.st_mtime - 86400))  # an older time counts too (Windows keeps it on copy)
    assert source_changed(meta, f)
    assert source_changed({}, f) and source_changed({"source_mtime": "junk"}, f)


def test_a_copied_in_database_with_an_older_date_is_noticed(localcv_path):
    cv = LocalCV(localcv_path)
    cv.build_index()
    cr.build_credits(cv)
    assert not cv.index_is_stale() and cr.credits_status(cv) == "ok"
    st = localcv_path.stat()
    os.utime(localcv_path, (st.st_atime, st.st_mtime - 3600))  # "copied" over, keeping an older date
    assert cv.index_is_stale() and cr.credits_status(cv) == "stale"
    cv.build_index()
    cr.build_credits(cv)
    assert not cv.index_is_stale() and cr.credits_status(cv) == "ok"
    cv.close()
