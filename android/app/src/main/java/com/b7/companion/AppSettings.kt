package com.b7.companion

import android.content.SharedPreferences
import org.json.JSONObject

enum class Destination(val label: String) {
    CHAT("Chat"), MEMORY("Memory"), PERSONALITY("Personality"), BEHAVIOR("Behavior"),
    VOICE_VISION("Voice & Vision"), SETTINGS("Settings")
}

data class AppSettings(
    val personality: PersonalityPreferences = PersonalityPreferences(),
    val naturalStyle: Boolean = true,
    val followUps: String = "rare",
    val verbosity: String = "personality",
    val historyRetention: String = "session",
    val proactiveEnabled: Boolean = false,
    val teasing: Int = 1,
    val checkIn: String = "weekly",
    val quietStart: String = "22:00",
    val quietEnd: String = "08:00",
    val dailyLimit: Int = 1,
    val darkMode: String = "system",
    val voiceName: String = "default",
    val voiceSpeed: String = "normal"
) {
    init {
        require(followUps in listOf("never", "rare", "sometimes"))
        require(verbosity in listOf("personality", "concise", "balanced", "detailed"))
        require(historyRetention in listOf("off", "session", "24h", "7d"))
        require(teasing in 0..4 && dailyLimit in 0..10)
        require(checkIn in listOf("daily", "weekly", "monthly"))
        require(darkMode in listOf("system", "light", "dark"))
        require(voiceName in listOf("default", "calm", "bright") && voiceSpeed in listOf("slow", "normal", "fast"))
        val time = Regex("(?:[01]\\d|2[0-3]):[0-5]\\d")
        require(quietStart.matches(time) && quietEnd.matches(time)) { "Use 24-hour times such as 22:00." }
    }

    fun behaviorJson(): JSONObject = JSONObject().put("natural_style", naturalStyle)
        .put("follow_up_frequency", followUps).put("verbosity", verbosity).put("history_retention", historyRetention)

    fun toJson(): JSONObject = JSONObject().put("personality", personality.toJson()).put("behavior", behaviorJson())
        .put("proactive", JSONObject().put("enabled", proactiveEnabled).put("teasing", teasing)
            .put("check_in", checkIn).put("quiet_start", quietStart).put("quiet_end", quietEnd).put("daily_limit", dailyLimit))
        .put("general", JSONObject().put("dark_mode", darkMode))
        .put("voice", JSONObject().put("voice_name", voiceName).put("speed", voiceSpeed))

    fun save(prefs: SharedPreferences) {
        prefs.edit().putString("app_settings", toJson().toString()).apply()
        personality.save(prefs)
        if (historyRetention in listOf("off", "session")) HistoryCache.clear(prefs)
    }

    companion object {
        fun load(prefs: SharedPreferences): AppSettings = try {
            prefs.getString("app_settings", null)?.let { fromJson(JSONObject(it)) }
                ?: AppSettings(personality = PersonalityPreferences.load(prefs))
        } catch (_: Exception) { AppSettings() }

        fun fromJson(json: JSONObject): AppSettings {
            val p = json.getJSONObject("personality")
            val b = json.getJSONObject("behavior")
            val a = json.getJSONObject("proactive")
            val v = json.getJSONObject("voice")
            return AppSettings(
                PersonalityPreferences(p.getInt("humor"), p.getInt("sarcasm"), p.getInt("friendliness"), p.getInt("directness"), p.getString("response_length")),
                b.getBoolean("natural_style"), b.getString("follow_up_frequency"), b.getString("verbosity"), b.getString("history_retention"),
                a.getBoolean("enabled"), a.getInt("teasing"), a.getString("check_in"), a.getString("quiet_start"), a.getString("quiet_end"), a.getInt("daily_limit"),
                json.getJSONObject("general").getString("dark_mode"), v.getString("voice_name"), v.getString("speed")
            )
        }
    }
}
