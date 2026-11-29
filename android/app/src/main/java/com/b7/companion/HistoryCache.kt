package com.b7.companion

import android.content.SharedPreferences
import java.security.MessageDigest
import org.json.JSONObject

data class HistoryTurn(val message: ChatMessage, val timestamp: Long, val persistAllowed: Boolean)
data class HistorySnapshot(val conversation: String, val turns: List<HistoryTurn>)

internal const val MAX_TRANSCRIPT_MESSAGES = 200
internal const val MAX_REQUEST_MESSAGES = 8

object HistoryCache {
    private const val MAX_CACHE_BYTES = 262_144
    private const val EXPANDED_RETENTION = "extended_history_retention"
    private const val DRAFT_RETENTION = "keep_chat_drafts"
    private const val DRAFT_PREFIX = "chat_draft_"
    private fun key(backend: String) = "chat_history_" + MessageDigest.getInstance("SHA-256")
        .digest(ChatApi.normalizeBaseUrl(backend).toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it.toInt() and 255) }

    fun ttl(mode: String): Long = when (mode) { "24h" -> 86_400_000L; "7d" -> 604_800_000L; else -> Long.MAX_VALUE }

    fun confirmExpandedRetention(prefs: SharedPreferences, mode: String) {
        require(mode == "24h" || mode == "7d")
        prefs.edit().putString(EXPANDED_RETENTION, mode).apply()
    }

    private fun cacheLimit(prefs: SharedPreferences, mode: String): Int =
        if (prefs.getString(EXPANDED_RETENTION, null) == mode) MAX_TRANSCRIPT_MESSAGES else MAX_REQUEST_MESSAGES

    fun clear(prefs: SharedPreferences) {
        val edit = prefs.edit().remove(EXPANDED_RETENTION)
        prefs.all.keys.filter { it.startsWith("chat_history_") }.forEach { edit.remove(it) }
        edit.apply()
        setDraftRetention(prefs, false)
    }

    fun clear(prefs: SharedPreferences, backend: String) {
        prefs.edit().remove(key(backend)).apply()
    }

    fun retainsDrafts(prefs: SharedPreferences): Boolean = prefs.getBoolean(DRAFT_RETENTION, false)

    fun setDraftRetention(prefs: SharedPreferences, enabled: Boolean) {
        val edit = prefs.edit().putBoolean(DRAFT_RETENTION, enabled)
        if (!enabled) prefs.all.keys.filter { it.startsWith(DRAFT_PREFIX) }.forEach { edit.remove(it) }
        edit.apply()
    }

    private fun draftKey(backend: String) = DRAFT_PREFIX + key(backend).removePrefix("chat_history_")

    fun saveDraft(prefs: SharedPreferences, backend: String, mode: String, draft: String, now: Long) {
        if (!retainsDrafts(prefs) || mode !in listOf("24h", "7d")) return
        val key = draftKey(backend)
        val edit = prefs.edit()
        if (draft.isBlank() || draft.codePointCount(0, draft.length) > 8000) edit.remove(key)
        else edit.putString(key, JSONObject().put("text", draft).put("timestamp", now).toString())
        edit.apply()
    }

    fun loadDraft(prefs: SharedPreferences, backend: String, mode: String, now: Long): String? {
        if (!retainsDrafts(prefs) || mode !in listOf("24h", "7d")) return null
        val key = draftKey(backend)
        val saved = prefs.getString(key, null) ?: return null
        val text = runCatching {
            val draft = JSONObject(saved)
            val timestamp = draft.getLong("timestamp")
            val content = draft.getString("text")
            content.takeIf { it.isNotBlank() && it.codePointCount(0, it.length) <= 8000
                && timestamp in 0..now && now - timestamp < ttl(mode) }
        }.getOrNull()
        if (text == null) prefs.edit().remove(key).apply()
        return text
    }

    private fun approved(pair: List<HistoryTurn>, mode: String, now: Long): Boolean =
        pair.size == 2 && pair[0].message.role == "user" && pair[1].message.role == "assistant" &&
            pair.all { it.persistAllowed && it.timestamp in 0..now && now - it.timestamp < ttl(mode) }

    fun save(prefs: SharedPreferences, backend: String, mode: String, conversation: String, turns: List<HistoryTurn>, now: Long) {
        if (mode !in listOf("24h", "7d")) return
        val prefix = """{"conversation":${JSONObject.quote(conversation)},"turns":["""
        var remaining = MAX_CACHE_BYTES - prefix.toByteArray(Charsets.UTF_8).size - 2
        val entries = ArrayDeque<String>()
        for (pair in turns.takeLast(cacheLimit(prefs, mode)).chunked(2).asReversed()) {
            if (!approved(pair, mode, now)) continue
            val entry = pair.joinToString(",") {
                JSONObject().put("role", it.message.role).put("content", it.message.content)
                    .put("timestamp", it.timestamp).toString()
            }
            val size = entry.toByteArray(Charsets.UTF_8).size + if (entries.isEmpty()) 0 else 1
            if (size > remaining) break
            entries.addFirst(entry)
            remaining -= size
        }
        val edit = prefs.edit()
        if (entries.isEmpty()) edit.remove(key(backend))
        else edit.putString(key(backend), prefix + entries.joinToString(",") + "]}")
        edit.apply()
    }

    fun load(prefs: SharedPreferences, backend: String, mode: String, now: Long): HistorySnapshot? {
        if (mode !in listOf("24h", "7d")) return null
        return try {
            val cached = prefs.getString(key(backend), null) ?: return null
            if (cached.toByteArray(Charsets.UTF_8).size > MAX_CACHE_BYTES) return null
            val json = JSONObject(cached)
            val context = json.getString("conversation")
            if (!context.matches(Regex("chat-[0-9a-f]{32}"))) return null
            val array = json.getJSONArray("turns")
            val start = maxOf(0, array.length() - cacheLimit(prefs, mode))
            val turns = (start until array.length()).map { index ->
                val item = array.getJSONObject(index)
                HistoryTurn(ChatMessage(item.getString("role"), item.getString("content")),
                    item.getLong("timestamp"), true)
            }.chunked(2).filter { approved(it, mode, now) }.flatten()
            if (turns.isEmpty()) { prefs.edit().remove(key(backend)).apply(); null }
            else { save(prefs, backend, mode, context, turns, now); HistorySnapshot(context, turns) }
        } catch (_: Exception) { null }
    }
}
