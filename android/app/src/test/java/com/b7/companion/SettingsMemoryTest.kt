package com.b7.companion

import android.content.SharedPreferences
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Real persistence/serialization logic with a small in-memory Android preferences adapter. */
class TestPreferences : SharedPreferences {
    private val values = mutableMapOf<String, Any?>()
    override fun getAll(): MutableMap<String, *> = values.toMutableMap()
    override fun getString(key: String?, defValue: String?): String? = values[key] as? String ?: defValue
    override fun getInt(key: String?, defValue: Int): Int = values[key] as? Int ?: defValue
    override fun getLong(key: String?, defValue: Long): Long = values[key] as? Long ?: defValue
    override fun getFloat(key: String?, defValue: Float): Float = values[key] as? Float ?: defValue
    override fun getBoolean(key: String?, defValue: Boolean): Boolean = values[key] as? Boolean ?: defValue
    override fun getStringSet(key: String?, defValues: MutableSet<String>?): MutableSet<String>? = defValues
    override fun contains(key: String?): Boolean = key in values
    override fun registerOnSharedPreferenceChangeListener(listener: SharedPreferences.OnSharedPreferenceChangeListener?) {}
    override fun unregisterOnSharedPreferenceChangeListener(listener: SharedPreferences.OnSharedPreferenceChangeListener?) {}
    override fun edit(): SharedPreferences.Editor = object : SharedPreferences.Editor {
        private val pending = mutableMapOf<String, Any?>()
        private var clearAll = false
        private fun put(key: String?, value: Any?): SharedPreferences.Editor { pending[key!!] = value; return this }
        override fun putString(key: String?, value: String?) = put(key, value)
        override fun putInt(key: String?, value: Int) = put(key, value)
        override fun putLong(key: String?, value: Long) = put(key, value)
        override fun putFloat(key: String?, value: Float) = put(key, value)
        override fun putBoolean(key: String?, value: Boolean) = put(key, value)
        override fun putStringSet(key: String?, value: MutableSet<String>?) = put(key, value)
        override fun remove(key: String?) = put(key, null)
        override fun clear(): SharedPreferences.Editor { clearAll = true; return this }
        override fun commit(): Boolean {
            if (clearAll) values.clear()
            pending.forEach { (key, value) -> if (value == null) values.remove(key) else values[key] = value }
            return true
        }
        override fun apply() { commit() }
    }
}

class SettingsMemoryTest {
    @Test fun emeraldPreferencePageAndChatUseSameIdentityAfterHistoryClear() {
        val fixture = generateSequence(java.io.File(System.getProperty("user.dir") ?: ".")) { it.parentFile }
            .map { java.io.File(it, "backend/tests/fixtures/emerald_l1_page.json") }.first { it.isFile }
        val page = JSONObject(fixture.readText())
        val memory = page.getJSONArray("items").getJSONObject(0)
        assertEquals("I like emerald green", memory.getString("text"))
        assertEquals(1, memory.getInt("level"))
        assertEquals(1, page.getJSONObject("counts").getInt("1"))
        assertEquals(0, page.getJSONObject("counts").getInt("4"))
        val prefs = TestPreferences()
        val url = "http://192.168.4.31:8000"
        val chatIdentity = DeviceIdentity.getOrCreate(prefs, url)
        HistoryCache.clear(prefs)
        assertEquals(chatIdentity, DeviceIdentity.getOrCreate(prefs, url))
        assertNotEquals(chatIdentity, DeviceIdentity.getOrCreate(prefs, "https://other.example"))
    }
    @Test fun sixFunctionalDestinationsAreStable() {
        assertEquals(listOf("Chat", "Memory", "Personality", "Behavior", "Voice & Vision", "Settings"), Destination.entries.map { it.label })
        assertEquals(listOf(Destination.CHAT, Destination.MEMORY, Destination.SETTINGS), primaryDestinations)
        assertEquals(5, MEMORY_LEVELS.size)
    }

    @Test fun draftsStayOnTheSelectedBackendUntilRetentionEnds() {
        val prefs = TestPreferences()
        val now = 100_000_000L
        val context = "chat-" + "a".repeat(32)
        val turns = listOf(HistoryTurn(ChatMessage("user", "Question"), now, true),
            HistoryTurn(ChatMessage("assistant", "Answer"), now, true))
        HistoryCache.setDraftRetention(prefs, true)
        HistoryCache.save(prefs, "https://one.example", "24h", context, turns, now)
        HistoryCache.saveDraft(prefs, "https://one.example", "24h", "One draft", now)
        HistoryCache.saveDraft(prefs, "https://other.example", "7d", "Other draft", now)
        HistoryCache.saveDraft(prefs, "https://session.example", "session", "Session draft", now)
        assertEquals("One draft", HistoryCache.loadDraft(prefs, "https://one.example", "24h", now))
        assertEquals("Other draft", HistoryCache.loadDraft(prefs, "https://other.example", "7d", now))
        assertNull(HistoryCache.loadDraft(prefs, "https://session.example", "24h", now))
        assertNull(HistoryCache.loadDraft(prefs, "https://one.example", "24h", now + 86_400_000L))
        HistoryCache.saveDraft(prefs, "https://one.example", "24h", " ", now)
        assertNull(HistoryCache.loadDraft(prefs, "https://one.example", "24h", now))
        HistoryCache.setDraftRetention(prefs, false)
        assertNull(HistoryCache.loadDraft(prefs, "https://other.example", "7d", now))
        assertEquals(turns, HistoryCache.load(prefs, "https://one.example", "24h", now)!!.turns)
    }

    @Test fun allSettingsPersistAndRoundTripServerShape() {
        val prefs = TestPreferences()
        val settings = AppSettings(personality = PersonalityPreferences(4, 0, 1, 4, "detailed"), naturalStyle = false,
            followUps = "never", verbosity = "balanced", historyRetention = "7d", proactiveEnabled = true,
            teasing = 4, checkIn = "daily", quietStart = "21:30", quietEnd = "09:00", dailyLimit = 3,
            darkMode = "dark", voiceName = "calm", voiceSpeed = "slow")
        settings.save(prefs)
        assertEquals(settings, AppSettings.load(prefs))
        assertEquals(settings, AppSettings.fromJson(JSONObject(settings.toJson().toString())))
        assertEquals(settings.personality, PersonalityPreferences.load(prefs))
    }

    @Test fun existingPersonalityIsMigratedAndInvalidSettingsFailSafely() {
        val prefs = TestPreferences()
        PersonalityPreferences(sarcasm = 4).save(prefs)
        assertEquals(4, AppSettings.load(prefs).personality.sarcasm)
        prefs.edit().putString("app_settings", "bad json").apply()
        assertEquals(AppSettings(), AppSettings.load(prefs))
        assertThrows(IllegalArgumentException::class.java) { AppSettings(quietStart = "25:00") }
        assertThrows(IllegalArgumentException::class.java) { AppSettings(dailyLimit = 99) }
    }

    @Test fun permanentLevelAndBulkDeletionNeedExplicitConfirmation() {
        assertThrows(IllegalArgumentException::class.java) { MemoryActions.level(1, 5, false) }
        assertTrue(MemoryActions.level(1, 5, true).getBoolean("confirm_permanent"))
        assertFalse(MemoryActions.level(1, 2, false).getBoolean("confirm_permanent"))
        assertThrows(IllegalArgumentException::class.java) { MemoryActions.bulk(setOf(1, 5), false) }
        assertTrue(MemoryActions.bulk(setOf(5), true).getBoolean("include_permanent"))
        assertFalse(MemoryActions.bulk(setOf(1, 2, 3), true).getBoolean("include_permanent"))
        assertTrue(MemoryActions.delete(1, true).getBoolean("confirmed"))
    }

    @Test fun historyRetentionIsBoundedScopedAndExpires() {
        val prefs = TestPreferences()
        val context = "chat-" + "a".repeat(32)
        val now = 100_000_000L
        val turns = (1..12).map { HistoryTurn(ChatMessage(if (it % 2 == 0) "assistant" else "user", "Safe $it"), now, true) }
        HistoryCache.save(prefs, "https://one.example", "24h", context, turns, now)
        assertEquals(8, HistoryCache.load(prefs, "https://one.example", "24h", now)!!.turns.size)
        assertNull(HistoryCache.load(prefs, "https://other.example", "24h", now))
        assertNull(HistoryCache.load(prefs, "https://one.example", "24h", now + 86_400_000L))
        assertTrue(prefs.all.keys.none { it.startsWith("chat_history_") })
    }

    @Test fun historyIsOptInAndDeniedTurnsAreNotWritten() {
        val prefs = TestPreferences()
        val context = "chat-" + "a".repeat(32)
        val denied = HistoryTurn(ChatMessage("user", "password: never-store-this"), 10, false)
        HistoryCache.save(prefs, "https://example.com", "session", context, listOf(denied), 10)
        assertTrue(prefs.all.isEmpty())
        HistoryCache.save(prefs, "https://example.com", "7d", context, listOf(denied), 10)
        assertFalse(prefs.all.values.any { it.toString().contains("never-store-this") })
        AppSettings(historyRetention = "off").save(prefs)
        assertTrue(prefs.all.keys.none { it.startsWith("chat_history_") })
    }

    @Test fun expandedOptInRestoresFiftyExchangesAndRespectsExpiry() {
        val prefs = TestPreferences()
        val context = "chat-" + "a".repeat(32)
        val address = "https://one.example"
        val now = 100_000_000L
        val turns = (1..50).flatMap {
            listOf(HistoryTurn(ChatMessage("user", "Question $it"), now, true),
                HistoryTurn(ChatMessage("assistant", "Answer $it"), now, true))
        }
        HistoryCache.save(prefs, address, "24h", context, turns, now)
        assertEquals(turns.takeLast(8), HistoryCache.load(prefs, address, "24h", now)?.turns)
        HistoryCache.confirmExpandedRetention(prefs, "24h")
        HistoryCache.save(prefs, address, "24h", context, turns, now)
        assertEquals(HistorySnapshot(context, turns), HistoryCache.load(prefs, address, "24h", now))
        assertNull(HistoryCache.load(prefs, address, "24h", now + HistoryCache.ttl("24h")))
        AppSettings(historyRetention = "off").save(prefs)
        HistoryCache.save(prefs, address, "24h", context, turns, now)
        assertEquals(turns.takeLast(8), HistoryCache.load(prefs, address, "24h", now)?.turns)
    }

    @Test fun byteBoundKeepsNewestCompleteUnicodeExchanges() {
        val prefs = TestPreferences()
        val context = "chat-" + "a".repeat(32)
        val address = "https://one.example"
        val now = 100_000_000L
        val turns = (1..30).flatMap {
            listOf(HistoryTurn(ChatMessage("user", "Question $it"), now, true),
                HistoryTurn(ChatMessage("assistant", "\uD83C\uDF19".repeat(8000)), now, true))
        }
        HistoryCache.confirmExpandedRetention(prefs, "7d")
        HistoryCache.save(prefs, address, "7d", context, turns, now)
        val stored = prefs.all.filterKeys { it.startsWith("chat_history_") }.values.single().toString()
        assertTrue(stored.toByteArray(Charsets.UTF_8).size <= 262_144)
        val restored = HistoryCache.load(prefs, address, "7d", now)!!.turns
        assertTrue(restored.size in 2 until turns.size && restored.size % 2 == 0)
        assertEquals(turns.takeLast(restored.size), restored)
    }

    @Test fun privateCredentialsAreNeverSentOverPublicHttp() {
        assertTrue(ChatApi.privateTransportAllowed("https://example.com"))
        assertTrue(ChatApi.privateTransportAllowed("http://192.168.1.20:8000"))
        assertTrue(ChatApi.privateTransportAllowed("http://192.168.4.31:8000"))
        assertTrue(ChatApi.privateTransportAllowed("http://127.0.0.1:8000"))
        assertFalse(ChatApi.privateTransportAllowed("http://8.8.8.8"))
        assertFalse(ChatApi.privateTransportAllowed("http://example.com"))
        assertThrows(ChatException::class.java) { ManagementApi.request("http://example.com", "a".repeat(43), "/settings") }
    }
}
