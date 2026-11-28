package com.b7.companion

import android.content.SharedPreferences
import java.security.MessageDigest
import org.json.JSONArray
import org.json.JSONObject

data class HistoryTurn(val message: ChatMessage, val timestamp: Long, val persistAllowed: Boolean)
data class HistorySnapshot(val conversation: String, val turns: List<HistoryTurn>)

object HistoryCache {
    private fun key(backend: String) = "chat_history_" + MessageDigest.getInstance("SHA-256")
        .digest(ChatApi.normalizeBaseUrl(backend).toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it.toInt() and 255) }

    fun ttl(mode: String): Long = when (mode) { "24h" -> 86_400_000L; "7d" -> 604_800_000L; else -> Long.MAX_VALUE }
    fun clear(prefs: SharedPreferences) {
        val edit = prefs.edit()
        prefs.all.keys.filter { it.startsWith("chat_history_") }.forEach { edit.remove(it) }
        edit.apply()
    }

    fun save(prefs: SharedPreferences, backend: String, mode: String, conversation: String, turns: List<HistoryTurn>, now: Long) {
        if (mode !in listOf("24h", "7d")) return
        val array = JSONArray()
        turns.filter { it.persistAllowed && it.timestamp <= now && now - it.timestamp < ttl(mode) }.takeLast(8).forEach {
            array.put(JSONObject().put("role", it.message.role).put("content", it.message.content.take(8000)).put("timestamp", it.timestamp))
        }
        // Only eight backend-approved recent turns, never an unbounded transcript.
        val json = JSONObject().put("conversation", conversation).put("turns", array).toString()
        if (json.toByteArray(Charsets.UTF_8).size <= 262144) prefs.edit().putString(key(backend), json).apply()
    }

    fun load(prefs: SharedPreferences, backend: String, mode: String, now: Long): HistorySnapshot? {
        if (mode !in listOf("24h", "7d")) return null
        return try {
            val json = JSONObject(prefs.getString(key(backend), null) ?: return null)
            val context = json.getString("conversation")
            if (!context.matches(Regex("chat-[0-9a-f]{32}"))) return null
            val array = json.getJSONArray("turns")
            val turns = (0 until array.length()).mapNotNull { index ->
                val item = array.getJSONObject(index)
                val at = item.getLong("timestamp")
                val role = item.getString("role")
                val text = item.getString("content")
                if (role !in listOf("user", "assistant") || text.length > 8000 || at > now || now - at >= ttl(mode)) null
                else HistoryTurn(ChatMessage(role, text), at, true)
            }.takeLast(8)
            if (turns.isEmpty()) { prefs.edit().remove(key(backend)).apply(); null }
            else { save(prefs, backend, mode, context, turns, now); HistorySnapshot(context, turns) }
        } catch (_: Exception) { null }
    }
}
