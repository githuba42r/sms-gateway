package com.a42r.smsgateway.pairing

import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/**
 * The server address, validated strictly because everything the phone later does (signed calls, doorbell checks, which
 * server may send SMS) is anchored to it. https only, a host, no credentials, no query or fragment, no path (the server
 * signs the request path without any sub-path prefix, so a sub-path deployment cannot work anyway).
 */
object ServerUrl {
    private fun bad(msg: String): Nothing = throw PairingFailure(PairingError.InvalidServerUrl, msg)

    /** Validates [raw] and returns the https URL. */
    fun parse(raw: String): HttpUrl {
        val url = raw.trim().toHttpUrlOrNull() ?: bad("The server address is not a valid URL")
        if (url.scheme != "https") bad("The server address must use https")
        if (url.host.isEmpty()) bad("The server address has no host")
        if (url.username.isNotEmpty() || url.password.isNotEmpty()) bad("The server address must not contain a user name or password")
        if (url.query != null) bad("The server address must not contain a query")
        if (url.fragment != null) bad("The server address must not contain a fragment")
        if (url.pathSegments.any { it == ".." || it == "." }) bad("The server address must not contain '..'")
        if (url.encodedPath != "/") bad("The server must be served at the root of its host (no path)")
        return url
    }

    /** `https://host[:port]`, no trailing slash. */
    fun normalized(url: HttpUrl): String = "https://" + hostLabel(url)

    fun hostLabel(url: HttpUrl): String = if (url.port == 443) url.host else "${url.host}:${url.port}"
    fun hostLabel(serverUrl: String): String = hostLabel(parse(serverUrl))

    /** A bare `host` or `host:port` typed by the user (no scheme, userinfo, path, query or fragment). */
    fun fromHostInput(input: String): HttpUrl {
        val t = input.trim()
        if (t.isEmpty()) bad("Enter the server host")
        if (t.any { it.isWhitespace() || it in "/\\@?#" } || "://" in t) bad("Enter only the server host, for example sms.example.com")
        val url = parse("https://$t")
        return url
    }
}
