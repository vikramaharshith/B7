package com.b7.companion

import android.os.Handler
import android.os.Looper
import android.content.SharedPreferences
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.ViewModel
import java.util.concurrent.Executors
import java.util.UUID

data class ChatLine(val speaker: String, val text: String, val failed: Boolean = false)

/** Retains an in-flight conversation on rotation; only successful turns enter history. */
class ChatState : ViewModel() {
    var message by mutableStateOf("")
    var busy by mutableStateOf(false)
        private set
    var error by mutableStateOf("")
        private set
    var mode by mutableStateOf("")
        private set
    val lines = mutableStateListOf<ChatLine>()
    private val history = ArrayDeque<HistoryTurn>()
    private val worker = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    @Volatile private var cleared = false
    private var devicePrefs: SharedPreferences? = null
    private var conversationId = "chat-" + UUID.randomUUID().toString().replace("-", "")
    private var historyBackend: String? = null
    private var backendGeneration = 0

    fun configureDevice(prefs: SharedPreferences) {
        devicePrefs = prefs
        if (historyBackend == null) switchBackend(prefs.getString("backend_url", "http://192.168.1.10:8000").orEmpty())
    }

    fun switchBackend(address: String) {
        if (historyBackend == address) return
        historyBackend = address
        backendGeneration++
        mode = ""; error = ""
        history.clear()
        lines.clear()
        conversationId = "chat-" + UUID.randomUUID().toString().replace("-", "")
        val prefs = devicePrefs ?: return
        try {
            val cached = HistoryCache.load(prefs, address, AppSettings.load(prefs).historyRetention, System.currentTimeMillis())
            if (cached != null) {
                conversationId = cached.conversation
                history.addAll(cached.turns)
                lines.addAll(cached.turns.map { ChatLine(if (it.message.role == "user") "You" else "B7", it.message.content) })
            }
        } catch (_: IllegalArgumentException) { /* invalid address can be corrected in Settings */ }
    }

    fun clearHistory() {
        history.clear()
        devicePrefs?.let { HistoryCache.clear(it) }
    }

    fun applyRetention(settings: AppSettings) {
        if (settings.historyRetention == "off") { clearHistory(); return }
        val now = System.currentTimeMillis()
        while (history.isNotEmpty() && now - history.first().timestamp >= HistoryCache.ttl(settings.historyRetention)) history.removeFirst()
        val prefs = devicePrefs ?: return
        historyBackend?.let { HistoryCache.save(prefs, it, settings.historyRetention, conversationId, history.toList(), now) }
    }

    fun submit(baseUrl: String, awake: Boolean, personality: PersonalityPreferences = PersonalityPreferences(), settings: AppSettings = AppSettings(personality = personality)) {
        val input = message.trim()
        if (input.isEmpty() || busy || !awake) return
        if (input.length > 8000) {
            error = "Use at most 8,000 characters."
            return
        }
        val address = try { ChatApi.normalizeBaseUrl(baseUrl) } catch (ex: IllegalArgumentException) {
            error = ex.message.orEmpty()
            return
        }
        switchBackend(baseUrl)
        val generation = backendGeneration
        val now = System.currentTimeMillis()
        while (history.isNotEmpty() && now - history.first().timestamp >= HistoryCache.ttl(settings.historyRetention)) history.removeFirst()
        if (settings.historyRetention == "off") clearHistory()
        val prior = history.map { it.message }
        // Re-sending the failed draft replaces its failed bubble.
        if (lines.lastOrNull()?.let { it.failed && it.text == input } == true) lines.removeAt(lines.lastIndex)
        val pendingIndex = lines.size
        lines.add(ChatLine("You", input))
        message = ""
        busy = true
        error = ""
        worker.execute {
            val result = runCatching {
                val prefs = devicePrefs ?: throw ChatException("Device identity unavailable. Reopen B7 before sending.")
                val token = DeviceIdentity.getOrCreate(prefs, address)
                ChatApi.send(address, input, prior, personality, token, conversationId, settings.behaviorJson())
            }
            main.post {
                if (!cleared && generation != backendGeneration) { busy = false }
                if (!cleared && generation == backendGeneration) {
                    result.onSuccess { reply ->
                        val currentSettings = devicePrefs?.let { AppSettings.load(it) } ?: settings
                        val display = reply.text + (reply.memoryLevel?.let { "\n\nSaved to L$it (verified by backend)" } ?: "")
                        lines.add(ChatLine("B7", display))
                        if (reply.resetHistory) {
                            clearHistory()
                        } else {
                            if (currentSettings.historyRetention != "off") {
                                history.addLast(HistoryTurn(ChatMessage("user", input), now, reply.historyAllowed))
                                history.addLast(HistoryTurn(ChatMessage("assistant", reply.text), now, reply.historyAllowed))
                            }
                        }
                        while (history.size > 8) history.removeFirst()
                        while (lines.size > 200) lines.removeAt(0)
                        devicePrefs?.let { HistoryCache.save(it, address, currentSettings.historyRetention, conversationId, history.toList(), System.currentTimeMillis()) }
                        mode = reply.mode
                    }.onFailure { ex ->
                        lines[pendingIndex] = lines[pendingIndex].copy(failed = true)
                        message = input
                        error = (ex as? ChatException)?.message ?: "Unable to send. Try again."
                    }
                    busy = false
                }
            }
        }
    }

    override fun onCleared() {
        cleared = true
        worker.shutdownNow()
        main.removeCallbacksAndMessages(null)
    }
}
