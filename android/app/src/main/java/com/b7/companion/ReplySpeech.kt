package com.b7.companion

internal fun completedSpeech(reply: ChatReply): String? {
    if (reply.mode != "groq" || reply.resetHistory || reply.memoryId != null) return null
    val text = reply.text.substringBefore("\n\nRelated saved memories on this phone:")
        .substringBefore("<b7-memory").trim()
    if (text.startsWith("No memory change was confirmed") ||
        text.startsWith("No new memory save is confirmed") ||
        text.startsWith("I updated the matching memory on this phone.") ||
        text in setOf("Memory saved.", "Memory corrected.", "Memory forgotten.", "Permanent memory saved.")) return null
    return text.takeIf { it.isNotBlank() }
}

/** The completion callback is an event. It never reads persisted chat history. */
internal class ReplySpeech(
    private val speak: (String, VoiceSettings) -> Unit,
    private val stop: () -> Unit,
) {
    private var foreground = false
    private var visible = false
    private var settings = VoiceSettings()

    fun setForeground(active: Boolean) {
        foreground = active
        if (!active) stop()
    }

    fun setChatVisible(active: Boolean) {
        if (visible && !active) stop()
        visible = active
    }

    fun update(value: VoiceSettings) {
        if (settings.spokenReplies && !value.spokenReplies) stop()
        settings = value
    }

    fun completed(text: String) {
        if (foreground && visible && settings.spokenReplies && text.isNotBlank()) speak(text, settings)
    }
}

internal fun speechParts(text: String, limit: Int): List<String> {
    require(limit >= 2)
    val parts = mutableListOf<String>()
    var remaining = text.trim()
    while (remaining.length > limit) {
        val space = remaining.lastIndexOf(' ', limit)
        var end = if (space > limit / 2) space else limit
        if (remaining[end - 1].isHighSurrogate() && remaining[end].isLowSurrogate()) end--
        parts += remaining.substring(0, end)
        remaining = remaining.substring(end).trimStart()
    }
    if (remaining.isNotEmpty()) parts += remaining
    return parts
}
