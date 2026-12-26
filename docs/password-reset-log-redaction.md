# Keeping password-reset links out of proxy logs

The emailed "Forgot password?" link is `https://<host>/password-reset/<token>`. Like the invitation
(`/invite/`), email verification (`/verify-email/`) and authenticator recovery (`/totp/recover/`) links, the
token is in the URL path, and anyone who can read it within its 30 minutes can choose a new password for the
account (and, with two-factor off, sign in). The app never writes request paths to a log itself; the reverse
proxy in front of it does, so the proxy has to skip this prefix as well.

## nginx

Add one line to the `map` that decides what is logged (the copy-ready config on *Settings → Authentication*,
step 5, and [self-hosting.md](self-hosting.md#reverse-proxy-and-tls), and every vhost already deployed, for example the
dev and production `sms.*` vhosts):

```nginx
map $request_uri $smsgw_loggable {
    default              1;
    ~^/invite/           0;
    ~^/verify-email/     0;
    ~^/totp/recover/     0;
    ~^/password-reset/   0;
}
```

`$request_uri` is the whole URI, so the line covers everything after the prefix. Then `nginx -t && nginx -s reload`.
Check: open a reset link, then `grep -c '/password-reset/' /var/log/nginx/<host>.access.log` must stay 0. The
error.log caveat of the other prefixes applies too (an upstream error can still print the request line).

## Caddy

Extend the matcher that `log_skip` uses:

```caddy
@tokens path /invite/* /verify-email/* /totp/recover/* /password-reset/*
```

## Notes

- `/password-reset` without a trailing slash is not a page; only `/password-reset/<token>` carries a token. The API call
  that uses the token (`POST /api/v1/auth/password-reset/complete`) sends it in the JSON body, which proxies do not log
  by default (keep it that way).
- The reset page is served with `Referrer-Policy: no-referrer` like the other link pages, and the page replaces the URL
  in the browser history once the password is set.
- Not yet done in this change: the copy-ready configs in `server/smsgw/web/snippets/` (and their copies in
  `docs/self-hosting.md` with the tests that compare them) still list only the three older prefixes. Add the line above
  there as well.
