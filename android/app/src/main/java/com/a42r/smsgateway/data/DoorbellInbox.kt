package com.a42r.smsgateway.data

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/**
 * Task 15 stub: parks the raw FCM data payloads (opaque doorbells) and any rotated
 * FCM token for Tasks 16/17 to consume. Payloads are ciphertext; nothing sensitive in plain.
 */
class DoorbellInbox(context: Context) {
    private val prefs = context.getSharedPreferences("gw_inbox", Context.MODE_PRIVATE)

    @Synchronized fun append(data: Map<String, String>, receivedAtMs: Long = System.currentTimeMillis()) {
        val arr = JSONArray(prefs.getString(KEY, "[]"))
        arr.put(JSONObject().put("at", receivedAtMs).put("data", JSONObject(data)))
        val trimmed = JSONArray()
        for (i in maxOf(0, arr.length() - MAX) until arr.length()) trimmed.put(arr.get(i))
        prefs.edit().putString(KEY, trimmed.toString()).apply()
    }

    @Synchronized fun count(): Int = JSONArray(prefs.getString(KEY, "[]")).length()
    @Synchronized fun drain(): List<JSONObject> {
        val arr = JSONArray(prefs.getString(KEY, "[]"))
        prefs.edit().remove(KEY).apply()
        return (0 until arr.length()).map { arr.getJSONObject(it) }
    }

    var pendingToken: String?
        get() = prefs.getString("pending_token", null)
        set(v) { prefs.edit().apply { if (v == null) remove("pending_token") else putString("pending_token", v) }.apply() }

    private companion object { const val KEY = "doorbells"; const val MAX = 50 }
}
