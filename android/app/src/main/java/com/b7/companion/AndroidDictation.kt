package com.b7.companion

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue

internal class AndroidDictation(
    private val context: Context,
    private val draft: () -> String,
    private val updateDraft: (String) -> Unit,
    private val stopPlayback: () -> Unit,
) {
    private val session = DictationSession()
    private val main = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private var foreground = false
    private var chatReady = false
    private var language = ""
    private var permissionGrantedWhilePaused = false
    private val captureLimit = Runnable { stopCapture() }
    private val resultLimit = Runnable { failure("Dictation timed out. Try again.") }

    var phase by mutableStateOf(DictationPhase.IDLE)
        private set
    var partial by mutableStateOf("")
        private set
    var notice by mutableStateOf("")
        private set

    private fun publish() {
        phase = session.phase
        partial = session.partial
        notice = session.notice
    }

    fun setChatReady(ready: Boolean) {
        if (chatReady == ready) return
        chatReady = ready
        if (!ready) cancel()
    }

    fun setForeground(active: Boolean) {
        foreground = active
        if (!active && session.phase != DictationPhase.PERMISSION) cancel()
        if (active && chatReady && permissionGrantedWhilePaused) {
            permissionGrantedWhilePaused = false
            permissionResult(true)
        }
    }

    fun tap(languageTag: String, requestPermission: () -> Unit) {
        if (!foreground || !chatReady) return
        if (session.phase == DictationPhase.IDLE) language = languageTag
        val action = session.tap(
            context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED,
            if (session.phase == DictationPhase.IDLE) onDeviceAvailable() || standardAvailable() else true,
        )
        publish()
        when (action) {
            MicAction.REQUEST_PERMISSION -> { stopPlayback(); requestPermission() }
            MicAction.START -> startPreferred()
            MicAction.STOP -> stopCapture()
            MicAction.NONE -> Unit
        }
    }

    fun permissionResult(granted: Boolean) {
        if (!chatReady || session.phase != DictationPhase.PERMISSION) return
        if (granted && !foreground) {
            permissionGrantedWhilePaused = true
            return
        }
        val start = session.permission(granted)
        publish()
        if (start) startPreferred()
    }

    private fun onDeviceAvailable(): Boolean =
        Build.VERSION.SDK_INT >= 31 &&
            runCatching { SpeechRecognizer.isOnDeviceRecognitionAvailable(context) }.getOrDefault(false)

    private fun standardAvailable(): Boolean =
        runCatching { SpeechRecognizer.isRecognitionAvailable(context) }.getOrDefault(false)

    private fun startPreferred() {
        stopPlayback()
        if (onDeviceAvailable() && Build.VERSION.SDK_INT >= 31 && start(onDevice = true)) return
        if (!standardAvailable() || !start(onDevice = false))
            failure("Speech recognition couldn't start. Check microphone access and speech services.")
    }

    private fun start(onDevice: Boolean): Boolean {
        if (!foreground || !chatReady) return false
        val service = runCatching {
            if (onDevice && Build.VERSION.SDK_INT >= 31)
                SpeechRecognizer.createOnDeviceSpeechRecognizer(context)
            else SpeechRecognizer.createSpeechRecognizer(context)
        }.getOrNull() ?: return false
        recognizer = service
        val listener = object : RecognitionListener {
            private var heardSpeech = false
            private fun current() = recognizer === service && foreground && chatReady

            override fun onBeginningOfSpeech() { if (current()) heardSpeech = true }

            override fun onEndOfSpeech() {
                if (!current()) return
                session.finishListening()
                publish()
                awaitResult()
            }

            override fun onPartialResults(results: Bundle?) {
                if (!current()) return
                session.preview(transcript(results))
                publish()
            }

            override fun onResults(results: Bundle?) {
                if (!current()) return
                release(cancel = false)
                session.complete(draft(), transcript(results))?.let(updateDraft)
                publish()
            }

            override fun onError(error: Int) {
                if (!current()) return
                if (onDevice && !heardSpeech && session.phase == DictationPhase.LISTENING &&
                    error in fallbackErrors && standardAvailable()) {
                    release(cancel = true)
                    if (start(onDevice = false)) return
                }
                failure(when (error) {
                    SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "No speech was recognized."
                    SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "Microphone permission is off."
                    SpeechRecognizer.ERROR_AUDIO -> "The microphone couldn't capture audio."
                    SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> "Speech recognition is busy. Try again."
                    SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED, SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE ->
                        "The speech service doesn't have that language available."
                    SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT -> "The speech service couldn't connect."
                    else -> "Speech recognition stopped. Try the microphone again."
                })
            }

            override fun onReadyForSpeech(params: Bundle?) = Unit
            override fun onRmsChanged(rmsdB: Float) = Unit
            override fun onBufferReceived(buffer: ByteArray?) = Unit
            override fun onEvent(eventType: Int, params: Bundle?) = Unit
        }
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
        if (language.isNotEmpty()) intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, language)
        if (onDevice) intent.putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
        return runCatching {
            service.setRecognitionListener(listener)
            main.postDelayed(captureLimit, 30_000)
            service.startListening(intent)
        }.isSuccess.also { if (!it) release(cancel = true) }
    }

    private fun stopCapture() {
        val service = recognizer ?: return
        session.finishListening()
        publish()
        awaitResult()
        if (runCatching { service.stopListening() }.isFailure) failure("Dictation couldn't finish. Try again.")
    }

    private fun awaitResult() {
        main.removeCallbacks(captureLimit)
        main.removeCallbacks(resultLimit)
        main.postDelayed(resultLimit, 5_000)
    }

    private fun transcript(results: Bundle?) =
        results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty()

    private fun release(cancel: Boolean) {
        main.removeCallbacks(captureLimit)
        main.removeCallbacks(resultLimit)
        val service = recognizer ?: return
        recognizer = null
        if (cancel) runCatching { service.cancel() }
        runCatching { service.destroy() }
    }

    private fun failure(message: String) {
        release(cancel = true)
        session.fail(message)
        publish()
    }

    fun cancel() {
        permissionGrantedWhilePaused = false
        release(cancel = true)
        session.cancel()
        publish()
    }

    private companion object {
        val fallbackErrors = setOf(SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED, SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE,
            SpeechRecognizer.ERROR_CLIENT, SpeechRecognizer.ERROR_SERVER_DISCONNECTED, SpeechRecognizer.ERROR_SERVER)
    }
}
