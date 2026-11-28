package com.b7.companion

import org.json.JSONObject

/** Enabled only by an explicitly diagnostic-enabled backend. No text or secrets. */
object MemoryTrace {
    fun chat(request: String?, stage: String, status: Int) {
        if (request?.matches(Regex("[0-9a-f]{32}")) != true ||
            stage !in setOf("http_received", "http_error", "reply_parsed", "parse_error", "receipt_error")) return
        runCatching { android.util.Log.i("B7Chat", "request=$request stage=$stage http=$status") }
    }
    fun event(stage: String, metadata: JSONObject?, count: Int = 0) {
        if (metadata == null) return
        val code = metadata.optString("code")
        val database = metadata.optString("database")
        val request = metadata.optString("request").takeIf { it.matches(Regex("[0-9a-f]{32}")) } ?: "none"
        if (!code.matches(Regex("[0-9a-f]{16}")) || !database.matches(Regex("[0-9a-f]{16}"))) return
        if (stage !in setOf("chat_reply", "management_received", "memory_composed")) return
        runCatching { android.util.Log.i("B7Memory", "request=$request stage=$stage code=$code database=$database count=${count.coerceAtLeast(0)}") }
    }
}
