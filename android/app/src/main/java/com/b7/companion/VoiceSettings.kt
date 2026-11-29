package com.b7.companion

import android.content.SharedPreferences

internal data class VoiceSettings(
    val spokenReplies: Boolean = false,
    val voiceId: String = "",
    val speed: Float = 1f,
    val recognitionLanguage: String = "",
) {
    fun save(prefs: SharedPreferences) {
        prefs.edit().putBoolean("voice_spoken_replies", spokenReplies).putString("voice_engine_voice", voiceId)
            .putFloat("voice_speech_speed", speed).putString("voice_recognition_language", recognitionLanguage).apply()
    }

    companion object {
        fun load(prefs: SharedPreferences) = VoiceSettings(
            spokenReplies = prefs.getBoolean("voice_spoken_replies", false),
            voiceId = prefs.getString("voice_engine_voice", "").orEmpty(),
            speed = prefs.getFloat("voice_speech_speed", 1f).takeIf { it in 0.5f..2f } ?: 1f,
            recognitionLanguage = prefs.getString("voice_recognition_language", "").orEmpty(),
        )
    }
}
