"""Spec §6.5: the API tokens page has the two panels (tabs built by tokens.js from tokentabs.js) and no legacy wording."""
from web.test_icon_lint import lint_html


def test_tokens_page_panels(w):
    html = w.client.get("/tokens").get_data(as_text=True)
    for needle in ('id="token-tabs"', 'role="tablist"', 'id="panel-tokens-api"', 'id="panel-tokens-extension"', 'id="ext-tokens"',
                   "tokentabs.js", "Created when you sign in from the browser extension. Each one is tied to one browser and can only "
                   "send messages, read messages and contact names. Revoke it to sign that browser out."):
        assert needle in html, needle
    assert "legacy" not in html.lower() and "not tied" not in html.lower()
    assert html.index('id="token-form"') < html.index('id="panel-tokens-extension"')     # the create form is on the API tab only
    assert not lint_html(html, "/tokens")
