package com.b7.companion

internal enum class DictationPhase { IDLE, PERMISSION, LISTENING, FINISHING }
internal enum class MicAction { NONE, REQUEST_PERMISSION, START, STOP }

/** A finite dictation session that can only produce an editable draft. */
internal class DictationSession {
    var phase = DictationPhase.IDLE
        private set
    var partial = ""
        private set
    var notice = ""
        private set

    fun tap(hasPermission: Boolean, recognizerAvailable: Boolean): MicAction = when (phase) {
        DictationPhase.IDLE -> {
            notice = ""
            when {
                !recognizerAvailable -> {
                    notice = "Speech recognition is unavailable on this phone."
                    MicAction.NONE
                }
                !hasPermission -> {
                    phase = DictationPhase.PERMISSION
                    MicAction.REQUEST_PERMISSION
                }
                else -> {
                    phase = DictationPhase.LISTENING
                    MicAction.START
                }
            }
        }
        DictationPhase.LISTENING -> {
            finishListening()
            MicAction.STOP
        }
        else -> MicAction.NONE
    }

    fun permission(granted: Boolean): Boolean {
        if (phase != DictationPhase.PERMISSION) return false
        if (!granted) fail("Microphone permission is off. You can enable it in Android settings.")
        else phase = DictationPhase.LISTENING
        return granted
    }

    fun finishListening() {
        if (phase == DictationPhase.LISTENING) phase = DictationPhase.FINISHING
    }

    fun preview(text: String) {
        if (phase == DictationPhase.LISTENING || phase == DictationPhase.FINISHING)
            partial = boundedText(text)
    }

    fun complete(draft: String, recognized: String): String? {
        if (phase != DictationPhase.LISTENING && phase != DictationPhase.FINISHING) return null
        val text = recognized.trim()
        if (text.isEmpty()) {
            fail("No speech was recognized.")
            return null
        }
        cancel()
        val current = draft.trimEnd()
        if (current.codePointCount(0, current.length) >= 8000) {
            notice = "The draft is full. Edit it before adding dictation."
            return null
        }
        return boundedText(if (current.isEmpty()) text else "$current $text")
    }

    fun fail(message: String) {
        cancel()
        notice = message
    }

    fun cancel() {
        phase = DictationPhase.IDLE
        partial = ""
        notice = ""
    }

    private fun boundedText(value: String): String =
        if (value.codePointCount(0, value.length) <= 8000) value else value.substring(0, value.offsetByCodePoints(0, 8000))
}
