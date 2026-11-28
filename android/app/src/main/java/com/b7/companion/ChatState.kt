package com.b7.companion

import android.os.Handler
import android.os.Looper
import android.content.SharedPreferences
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.ViewModel
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.UUID

data class ChatLine(val speaker: String, val text: String, val failed: Boolean = false)

private fun mainDispatcher(): (Runnable) -> Unit {
    val handler = Handler(Looper.getMainLooper())
    return { handler.post(it) }
}

private fun newConversation() = "chat-" + UUID.randomUUID().toString().replace("-", "")

/** Retains an in-flight conversation on rotation; only successful turns enter history. */
class ChatState internal constructor(
    private val worker: ExecutorService,
    private val dispatch: (Runnable) -> Unit,
) : ViewModel() {
    constructor() : this(Executors.newSingleThreadExecutor(), mainDispatcher())

    var message by mutableStateOf("")
    var busy by mutableStateOf(false)
        private set
    var error by mutableStateOf("")
        private set
    var mode by mutableStateOf("")
        private set
    val lines = mutableStateListOf<ChatLine>()
    private val history = ArrayDeque<HistoryTurn>()
    private val drafts = LinkedHashMap<String, String>()
    private var pendingDraft: Pair<String, String>? = null
    @Volatile private var cleared = false
    private var devicePrefs: SharedPreferences? = null
    private var conversationId = newConversation()
    private var historyBackend: String? = null
    private var backendGeneration = 0
    private var historyGeneration = 0

    fun configureDevice(prefs: SharedPreferences) {
        devicePrefs = prefs
        if (historyBackend == null) switchBackend(prefs.getString("backend_url", "http://192.168.1.10:8000").orEmpty())
    }

    fun switchBackend(value: String) {
        val address = try { ChatApi.normalizeBaseUrl(value) } catch (_: IllegalArgumentException) { return }
        if (historyBackend == address) return
        historyBackend?.let { previous ->
            val draft = message.ifBlank { pendingDraft?.takeIf { it.first == previous }?.second.orEmpty() }
            if (draft.isNotBlank()) {
                drafts[previous] = draft
                if (drafts.size > 8) drafts.remove(drafts.keys.first())
            }
        }
        historyBackend = address
        backendGeneration++
        message = drafts.remove(address).orEmpty()
        mode = ""; error = ""
        history.clear()
        lines.clear()
        conversationId = newConversation()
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
        clearCachedHistory()
        historyGeneration++
        conversationId = newConversation()
    }

    private fun clearCachedHistory() {
        history.clear()
        val address = historyBackend ?: return
        devicePrefs?.let { HistoryCache.clear(it, address) }
    }

    fun applyRetention(settings: AppSettings) {
        if (settings.historyRetention == "off") { clearHistory(); return }
        val now = System.currentTimeMillis()
        while (history.isNotEmpty() && now - history.first().timestamp >= HistoryCache.ttl(settings.historyRetention)) history.removeFirst()
        val prefs = devicePrefs ?: return
        historyBackend?.let { HistoryCache.save(prefs, it, settings.historyRetention, conversationId, history.toList(), now) }
    }

    fun submit(baseUrl: String, awake: Boolean, personality: PersonalityPreferences = PersonalityPreferences(), settings: AppSettings = AppSettings(personality = personality)) {
        if (busy || !awake) return
        val address = try { ChatApi.normalizeBaseUrl(baseUrl) } catch (ex: IllegalArgumentException) {
            error = ex.message.orEmpty()
            return
        }
        switchBackend(address)
        val input = message.trim()
        if (input.isEmpty()) return
        if (input.codePointCount(0, input.length) > 8000) {
            error = "Use at most 8,000 characters."
            return
        }
        val generation = backendGeneration
        val contextGeneration = historyGeneration
        val context = conversationId
        val prefs = devicePrefs
        val now = System.currentTimeMillis()
        while (history.isNotEmpty() && now - history.first().timestamp >= HistoryCache.ttl(settings.historyRetention)) history.removeFirst()
        if (settings.historyRetention == "off") clearCachedHistory()
        val prior = history.takeLast(MAX_REQUEST_MESSAGES).map { it.message }
        // Re-sending the failed draft replaces its failed bubble.
        if (lines.lastOrNull()?.let { it.failed && it.text == input } == true) lines.removeAt(lines.lastIndex)
        val pendingIndex = lines.size
        lines.add(ChatLine("You", input))
        pendingDraft = address to input
        message = ""
        busy = true
        error = ""
        worker.execute {
            val result = runCatching {
                if (prefs == null) throw ChatException("Device identity unavailable. Reopen B7 before sending.")
                val token = DeviceIdentity.getOrCreate(prefs, address)
                ChatApi.send(address, input, prior, personality, token, context, settings.behaviorJson())
            }
            if (cleared) return@execute
            dispatch(Runnable {
                if (cleared) return@Runnable
                busy = false
                pendingDraft = null
                if (generation != backendGeneration) return@Runnable
                val failure = result.exceptionOrNull()
                if (contextGeneration != historyGeneration || failure != null) {
                    lines[pendingIndex] = lines[pendingIndex].copy(failed = true)
                    message = input
                    error = if (contextGeneration != historyGeneration) "Chat history changed. Send your message again."
                        else (failure as? ChatException)?.message ?: "Unable to send. Try again."
                    return@Runnable
                }
                val reply = result.getOrThrow()
                val currentSettings = prefs?.let { AppSettings.load(it) } ?: settings
                val display = reply.text + (reply.memoryLevel?.let { "\n\nSaved to L$it (verified by backend)" } ?: "")
                lines.add(ChatLine("B7", display))
                if (reply.resetHistory) {
                    // Explicit commands may require a follow-up in this same conversation.
                    clearCachedHistory()
                } else if (currentSettings.historyRetention != "off") {
                    history.addLast(HistoryTurn(ChatMessage("user", input), now, reply.historyAllowed))
                    history.addLast(HistoryTurn(ChatMessage("assistant", reply.text), now, reply.historyAllowed))
                    while (history.size > MAX_TRANSCRIPT_MESSAGES) history.removeFirst()
                    if (prefs != null) {
                        HistoryCache.save(prefs, address, currentSettings.historyRetention, context, history.toList(), System.currentTimeMillis())
                    }
                }
                while (lines.size > MAX_TRANSCRIPT_MESSAGES) lines.removeAt(0)
                mode = reply.mode
            })
        }
    }

    override fun onCleared() {
        cleared = true
        worker.shutdownNow()
    }
}
