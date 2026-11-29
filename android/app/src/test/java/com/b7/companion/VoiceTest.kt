package com.b7.companion

import org.junit.Assert.*
import org.junit.Test

class VoiceTest {
    @Test fun permissionIsRequestedOnlyForAnAvailableRecognizer() {
        val session = DictationSession()
        assertEquals(MicAction.NONE, session.tap(false, false))
        assertTrue(session.notice.contains("unavailable"))
        assertEquals(MicAction.REQUEST_PERMISSION, session.tap(false, true))
        assertEquals(MicAction.NONE, session.tap(false, true))
        assertFalse(session.permission(false))
        assertEquals(DictationPhase.IDLE, session.phase)
        assertTrue(session.notice.contains("permission"))
        assertEquals(MicAction.REQUEST_PERMISSION, session.tap(false, true))
        assertTrue(session.permission(true))
        assertEquals(DictationPhase.LISTENING, session.phase)
    }

    @Test fun partialIsPreviewAndFinalOnlyEditsTheDraft() {
        val session = DictationSession()
        assertEquals(MicAction.START, session.tap(true, true))
        session.preview("partial words")
        assertEquals("partial words", session.partial)
        assertEquals(MicAction.STOP, session.tap(true, true))
        assertEquals(DictationPhase.FINISHING, session.phase)
        assertEquals(MicAction.NONE, session.tap(true, true))
        assertEquals("Typed prefix complete words", session.complete("Typed prefix", "complete words"))
        assertEquals(DictationPhase.IDLE, session.phase)
        assertEquals("", session.partial)
        assertNull(session.complete("original draft", "duplicate callback"))
    }

    @Test fun automaticEndCancellationSilenceAndErrorsDoNotReplaceDraft() {
        val session = DictationSession()
        session.tap(true, true)
        session.finishListening()
        assertEquals("final", session.complete("", "final"))
        session.tap(true, true)
        session.preview("discard this")
        session.cancel()
        assertEquals("", session.partial)
        assertNull(session.complete("original", "stale callback"))
        session.tap(true, true)
        assertNull(session.complete("original", " "))
        assertTrue(session.notice.contains("No speech"))
        session.tap(true, true)
        session.fail("Speech network unavailable.")
        assertEquals(DictationPhase.IDLE, session.phase)
        assertNull(session.complete("original", "stale callback"))
    }

    @Test fun speechIsOptInStopsWhenDisabledAndDoesNotReplayAcrossRecreation() {
        val events = mutableListOf<String>()
        fun newSpeech() = ReplySpeech({ text, _ -> events += text }, { events += "stop" }).apply {
            setForeground(true)
            setChatVisible(true)
        }
        val speech = newSpeech()
        speech.completed("silent")
        assertTrue(events.isEmpty())
        speech.update(VoiceSettings(spokenReplies = true))
        speech.completed("first")
        speech.update(VoiceSettings())
        speech.completed("silent again")
        assertEquals(listOf("first", "stop"), events)
        newSpeech().update(VoiceSettings(spokenReplies = true))
        assertEquals(listOf("first", "stop"), events)
        speech.update(VoiceSettings(spokenReplies = true))
        speech.setForeground(false)
        speech.completed("background")
        assertEquals(listOf("first", "stop", "stop"), events)
    }

    @Test fun speechSelectsOnlyCompletedAiTextAndSplitsLongUtterancesSafely() {
        assertNull(completedSpeech(ChatReply("Demo", "demo")))
        assertNull(completedSpeech(ChatReply("Local command", "local")))
        assertNull(completedSpeech(ChatReply("Memory corrected.", "groq", true)))
        assertNull(completedSpeech(ChatReply("No memory change was confirmed on this phone.", "groq")))
        assertEquals("Answer", completedSpeech(ChatReply("Answer\n\nRelated saved memories on this phone:\n- metadata", "groq")))
        assertEquals("Answer", completedSpeech(ChatReply("Answer<b7-memory>hidden", "groq")))
        assertEquals(listOf("a", "🙂", "bc"), speechParts("a🙂bc", 2))
    }

    @Test fun voiceSettingsPersistLocallyAndDefaultToSilent() {
        val prefs = TestPreferences()
        assertEquals(VoiceSettings(), VoiceSettings.load(prefs))
        val set = VoiceSettings(true, "installed-voice", 1.5f, "fr")
        set.save(prefs)
        assertEquals(set, VoiceSettings.load(prefs))
        assertFalse(AppSettings().toJson().toString().contains("installed-voice"))
    }
}
