"""/login?next=: same-origin path-and-query only (spec §3.1); every open-redirect attempt is dropped."""
from urllib.parse import quote

import pytest

from smsgw.api.web import safe_next

BAD = ["//evil.example/", "///evil.example", "/\\evil.example", "/\\/evil.example", "https://evil.example/", "http:/evil",
       "javascript:alert(1)", "evil.example", "", " /x", "/a b", "/a\tb", "/a\nb", "/é", "/" + "a" * 2048, "\\\\evil"]


@pytest.mark.parametrize("v", BAD)
def test_safe_next_refuses(v):
    assert safe_next(v) is None


@pytest.mark.parametrize("v", ["/", "/tokens", "/oauth/authorize?client_id=smsgw-extension&state=a%20b&x=%2F%2Fevil"])
def test_safe_next_accepts(v):
    assert safe_next(v) == v


@pytest.mark.parametrize("v", BAD)
def test_login_page_ignores_bad_next(w, v):
    anon = w.app.test_client()
    html = anon.get("/login?next=" + quote(v, safe="")).get_data(as_text=True)
    assert "data-next" not in html
    r = w.client.get("/login?next=" + quote(v, safe=""))          # signed in: plain home, never the attacker's URL
    assert r.status_code == 302 and r.headers["Location"] == "/"


def test_login_page_keeps_a_good_next(w):
    r = w.client.get("/login?next=%2Ftokens")
    assert r.status_code == 302 and r.headers["Location"] == "/tokens"
    assert 'data-next="/tokens"' in w.app.test_client().get("/login?next=%2Ftokens").get_data(as_text=True)
