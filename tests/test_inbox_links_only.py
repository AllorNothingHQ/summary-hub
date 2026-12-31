import logging

import pytest

from summary_hub import intake
from summary_hub.library import Catalog
from test_p5 import app_for, claim


@pytest.mark.parametrize("name", ["list.csv", "list.url", "list.txt"])
def test_uploaded_list_queues_links_but_never_server_files(tmp_path, caplog, name):
    s, app = app_for(tmp_path)
    secret = tmp_path / "private.mp4"
    secret.write_bytes(b"x")
    text = f'https://example.com/v/1\n{secret}\n"{secret}"\n'
    r = claim(app).post("/upload", files=[("files", (name, text.encode(), "text/plain"))])
    assert r.status_code == 303
    cat = Catalog(s.catalog_path)
    with caplog.at_level(logging.WARNING):
        res = intake.scan_inbox(cat, s.processing_dir, wait_stable=False, settings=s)
    assert [r["source"] for r in cat.rows()] == ["https://example.com/v/1"]
    assert res.queued == 1 and "2 line(s) without a link" in caplog.text
