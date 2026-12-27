"""Tests for sending pages compressed."""

import gzip

import pytest
from flask import Flask, Response

from pikaraoke.lib.compression import compress

PAGE = "<p>song</p>" * 1000


@pytest.fixture
def client():
    app = Flask(__name__)
    app.after_request(compress)
    app.add_url_rule("/page", "page", lambda: PAGE)
    app.add_url_rule("/short", "short", lambda: "ok")
    app.add_url_rule("/video", "video", lambda: Response(PAGE, mimetype="video/mp4"))
    app.add_url_rule("/live", "live", lambda: Response(iter([PAGE]), mimetype="text/html"))
    return app.test_client()


def test_a_page_arrives_complete_and_much_smaller(client):
    response = client.get("/page", headers={"Accept-Encoding": "gzip, br"})
    assert response.headers["Content-Encoding"] == "gzip"
    assert int(response.headers["Content-Length"]) == len(response.data) < len(PAGE) / 10
    assert gzip.decompress(response.data).decode() == PAGE


@pytest.mark.parametrize(
    "path, accepts", [("/page", ""), ("/short", "gzip"), ("/video", "gzip"), ("/live", "gzip")]
)
def test_everything_else_goes_out_as_it_is(client, path, accepts):
    assert "Content-Encoding" not in client.get(path, headers={"Accept-Encoding": accepts}).headers
