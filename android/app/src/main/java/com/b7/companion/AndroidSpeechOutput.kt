package com.b7.companion

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Handler
import android.os.Looper
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.speech.tts.Voice
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.util.Locale

internal class AndroidSpeechOutput(private val context: Context) {
    private val main = Handler(Looper.getMainLooper())
    private val audio = context.getSystemService(AudioManager::class.java)
    private val attributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()
    private var focus: AudioFocusRequest? = null
    private var engine: TextToSpeech? = null
    private var generation = 0
    private var utterance = 0L
    private var activePrefix: String? = null
    private var lastPart: String? = null
    private var pending: Pair<String, VoiceSettings>? = null
    private var ready = false
    private val initializationLimit = Runnable { unavailable() }
    var voices by mutableStateOf<List<Voice>>(emptyList())
        private set
    var notice by mutableStateOf("")
        private set

    fun prepare() {
        if (engine != null) return
        notice = ""
        val id = ++generation
        try {
            engine = TextToSpeech(context) { status ->
                // Some engines notify before the constructor returns.
                main.post {
                    if (id != generation) return@post
                    main.removeCallbacks(initializationLimit)
                    val tts = engine
                    if (status != TextToSpeech.SUCCESS || tts == null) {
                        unavailable()
                        return@post
                    }
                    configure(tts, id)
                }
            }
            main.postDelayed(initializationLimit, 8_000)
        } catch (_: RuntimeException) {
            unavailable()
        }
    }

    private fun configure(tts: TextToSpeech, id: Int) {
        try {
            voices = tts.voices.orEmpty().filter { !it.isNetworkConnectionRequired &&
                TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED !in it.features.orEmpty() }
                .sortedWith(compareBy({ it.locale.getDisplayName() }, { it.name }))
            if (voices.isEmpty() || tts.setAudioAttributes(attributes) == TextToSpeech.ERROR ||
                tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                    override fun onStart(utteranceId: String?) = Unit
                    override fun onDone(utteranceId: String?) {
                        main.post { if (id == generation && utteranceId == lastPart && lastPart != null) playbackFinished() }
                    }
                    @Deprecated("Required by the Android callback API")
                    override fun onError(utteranceId: String?) = playbackError(id, utteranceId)
                    override fun onError(utteranceId: String?, errorCode: Int) = playbackError(id, utteranceId)
                    override fun onStop(utteranceId: String?, interrupted: Boolean) {
                        main.post {
                            if (id == generation && activePrefix?.let { utteranceId?.startsWith(it) } == true) stop()
                        }
                    }
                }) == TextToSpeech.ERROR) {
                unavailable()
                return
            }
            ready = true
            val next = pending
            pending = null
            if (next != null) play(next.first, next.second)
        } catch (_: RuntimeException) {
            unavailable()
        }
    }

    private fun playbackError(id: Int, part: String?) {
        main.post {
            if (id == generation && activePrefix?.let { part?.startsWith(it) } == true)
                failPlayback("Spoken reply couldn't finish.")
        }
    }

    fun speak(text: String, settings: VoiceSettings) {
        stop()
        notice = ""
        if (ready) play(text, settings) else {
            pending = text to settings
            prepare()
        }
    }

    private fun play(text: String, settings: VoiceSettings) {
        val tts = engine ?: return
        try {
            val locale = Locale.getDefault()
            val voice = voices.firstOrNull { it.name == settings.voiceId }
                ?: voices.firstOrNull { it.name == tts.defaultVoice?.name }
                ?: voices.firstOrNull { it.locale == locale }
                ?: voices.firstOrNull { it.locale.language == locale.language }
                ?: voices.firstOrNull()
            if (voice == null || tts.setVoice(voice) == TextToSpeech.ERROR ||
                tts.setSpeechRate(settings.speed) == TextToSpeech.ERROR) {
                failPlayback("The selected Android voice is unavailable.")
                return
            }
            val manager = audio ?: return failPlayback("Android couldn't start audio playback.")
            val prefix = "b7-" + (++utterance) + "-"
            val request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                .setAudioAttributes(attributes).setWillPauseWhenDucked(true)
                .setOnAudioFocusChangeListener({ change -> if (change < 0 && activePrefix == prefix) stop() }, main)
                .build()
            if (manager.requestAudioFocus(request) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
                failPlayback("Android audio is in use. This reply was displayed silently.")
                return
            }
            focus = request
            activePrefix = prefix
            val parts = speechParts(text, TextToSpeech.getMaxSpeechInputLength())
            lastPart = prefix + parts.lastIndex
            for ((index, part) in parts.withIndex()) {
                val mode = if (index == 0) TextToSpeech.QUEUE_FLUSH else TextToSpeech.QUEUE_ADD
                if (tts.speak(part, mode, null, prefix + index) != TextToSpeech.SUCCESS) {
                    failPlayback("Spoken reply couldn't start.")
                    return
                }
            }
        } catch (_: RuntimeException) {
            failPlayback("Spoken reply couldn't start.")
        }
    }

    fun stop() {
        pending = null
        if (activePrefix != null) runCatching { engine?.stop() }
        playbackFinished()
    }

    private fun playbackFinished() {
        activePrefix = null
        lastPart = null
        val request = focus
        focus = null
        if (request != null) runCatching { audio?.abandonAudioFocusRequest(request) }
    }

    private fun failPlayback(message: String) {
        stop()
        notice = message
    }

    private fun unavailable() {
        release()
        notice = "Android text-to-speech is unavailable. Check your installed offline voices."
    }

    fun release() {
        stop()
        main.removeCallbacks(initializationLimit)
        generation++
        ready = false
        val tts = engine
        engine = null
        voices = emptyList()
        runCatching { tts?.shutdown() }
    }
}
