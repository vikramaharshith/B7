package com.b7.companion

import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.SocketTimeoutException
import java.net.URI
import java.net.URL

data class ChatMessage(val role: String, val content: String)
data class ChatReply(val text: String, val mode: String, val resetHistory: Boolean = false, val historyAllowed: Boolean = false,
                     val memoryId: Int? = null, val memoryLevel: Int? = null, val databaseFingerprint: String? = null,
                     val proposals: JSONArray? = null, val recallTerms: JSONArray? = null)
class ChatException(message: String) : IOException(message)

/** Android's built-in HTTP/JSON support; no networking library or device credentials. */
object ChatApi {
    private fun providerError(connection: HttpURLConnection): String {
        // Fixed codes only. Never display provider bodies or arbitrary header text.
        val retry = connection.getHeaderField("Retry-After")?.toIntOrNull()?.takeIf { it in 0..86400 }
        val message = when (connection.getHeaderField("X-B7-Provider-Error")) {
            "rate_limit" -> if (retry != null) "AI provider rate limit reached. Try again in ${retry}s."
                else "AI provider rate limit reached. Try again shortly."
            "timeout" -> "AI provider timed out. Try again shortly."
            "network" -> "Backend could not reach the AI provider. Try again shortly."
            "completion_limit" -> "AI reply reached its generation limit. Please retry with a shorter request."
            "response_json", "response_schema", "structured_rejected", "structured_json", "structured_schema", "structured_size" -> "AI provider returned an invalid response. Try again shortly."
            else -> "AI provider unavailable. Try again shortly."
        }
        return "$message No memory save was confirmed."
    }
    // Never display FastAPI's input/ctx or arbitrary server text: these can contain private data.
    private fun validationError(connection: HttpURLConnection): String {
        val fallback = "Chat request rejected (HTTP 422). Check app/backend compatibility."
        return try {
            val body = connection.errorStream?.bufferedReader(Charsets.UTF_8)?.use { reader ->
                val result = StringBuilder()
                val buffer = CharArray(1024)
                while (result.length < 16384) {
                    val count = reader.read(buffer, 0, minOf(buffer.size, 16384 - result.length))
                    if (count < 0) break
                    result.append(buffer, 0, count)
                }
                result.toString()
            } ?: return fallback
            val detail = JSONObject(body).opt("detail")
            if (detail == "Memory-enabled chat requires a conversation ID.") {
                return "Chat requires a conversation ID. Update the app and retry."
            }
            val errors = detail as? JSONArray ?: return fallback
            val fields = setOf("message", "history", "role", "content", "personality", "humor", "sarcasm",
                "friendliness", "directness", "response_length", "conversation_id", "behavior",
                "natural_style", "follow_up_frequency", "verbosity", "history_retention", "phone_memory")
            val descriptions = (0 until minOf(errors.length(), 3)).mapNotNull { index ->
                val error = errors.optJSONObject(index) ?: return@mapNotNull null
                val loc = error.optJSONArray("loc") ?: return@mapNotNull null
                val path = (0 until loc.length()).mapNotNull { loc.opt(it) as? String }
                    .filter { it in fields }.joinToString(".").ifEmpty { "request" }
                val reason = when (error.optString("type")) {
                    "missing" -> "required field missing"
                    "extra_forbidden" -> "unsupported field; check app/backend versions"
                    "string_too_short", "string_too_long" -> if (path == "message" || path == "history.content")
                        "use 1–8,000 characters" else "invalid text length"
                    "too_long" -> "too many items"
                    "literal_error" -> "unsupported option"
                    "string_pattern_mismatch" -> "invalid format"
                    "int_type", "bool_type", "string_type", "list_type", "model_attributes_type", "model_type" -> "invalid value type"
                    "greater_than_equal", "less_than_equal" -> "value out of range"
                    "value_error" -> if (path == "message") "must not be blank" else "invalid value"
                    else -> "invalid value; check app/backend compatibility"
                }
                "$path: $reason"
            }.distinct()
            if (descriptions.isEmpty()) fallback else "Chat rejected: ${descriptions.joinToString("; ")}."
        } catch (_: Exception) { fallback }
    }
    fun privateTransportAllowed(base: String): Boolean {
        val uri = URI(normalizeBaseUrl(base))
        if (uri.scheme == "https") return true
        val host = uri.host.trim('[', ']')
        if (host in listOf("localhost", "::1")) return true
        val parts = host.split('.').map { it.toIntOrNull() }
        if (parts.size != 4 || parts.any { it == null || it !in 0..255 }) return false
        val a = parts[0]!!; val b = parts[1]!!
        return a == 127 || a == 10 || (a == 192 && b == 168) || (a == 172 && b in 16..31)
    }
    fun normalizeBaseUrl(value: String): String {
        val address = value.trim().trimEnd('/')
        val uri = try { URI(address) } catch (_: Exception) { null }
        require(uri != null && uri.scheme in listOf("http", "https") &&
            !uri.host.isNullOrBlank() && uri.rawUserInfo == null &&
            uri.rawQuery == null && uri.rawFragment == null &&
            (uri.port == -1 || uri.port in 1..65535)) {
            "Enter an http:// or https:// backend address (no credentials, query or fragment)."
        }
        return address
    }

    fun send(
        baseUrl: String, message: String, history: List<ChatMessage>,
        personality: PersonalityPreferences = PersonalityPreferences(),
        deviceToken: String? = null, conversationId: String? = null, behavior: JSONObject? = null,
        phoneRecords: JSONArray? = null, phoneWrites: Boolean = true
    ): ChatReply {
        require((deviceToken == null && conversationId == null) ||
            (deviceToken?.matches(Regex("[A-Za-z0-9_-]{43}")) == true &&
             conversationId?.matches(Regex("chat-[0-9a-f]{32}")) == true)) { "Invalid device or conversation identity." }
        if (deviceToken != null && !privateTransportAllowed(baseUrl)) throw ChatException("Use HTTPS for private data. HTTP is limited to trusted private LAN addresses.")
        val endpoint = URL(normalizeBaseUrl(baseUrl) + "/chat")
        val messages = JSONArray()
        history.takeLast(MAX_REQUEST_MESSAGES).forEach {
            // Longer explanations remain fully visible; bound only the next request's history.
            val content = it.content
            val bounded = if (content.codePointCount(0, content.length) > 8000)
                content.substring(0, content.offsetByCodePoints(0, 8000)) else content
            messages.put(JSONObject().put("role", it.role).put("content", bounded))
        }
        val payload = JSONObject().put("message", message).put("history", messages)
            .put("personality", personality.toJson())
        if (conversationId != null) payload.put("conversation_id", conversationId)
        if (behavior != null) payload.put("behavior", behavior)
        if (phoneRecords != null) payload.put("phone_memory", JSONObject().put("records", phoneRecords).put("allow_writes", phoneWrites))
        val connection = endpoint.openConnection() as HttpURLConnection
        try {
            connection.requestMethod = "POST"
            connection.connectTimeout = 7000
            connection.readTimeout = 55000
            connection.instanceFollowRedirects = false
            connection.doOutput = true
            connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
            connection.setRequestProperty("Accept", "application/json")
            if (deviceToken != null) connection.setRequestProperty("X-B7-Device-Token", deviceToken)
            connection.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
            val status = connection.responseCode
            val requestId = connection.getHeaderField("X-B7-Request-ID").takeIf {
                connection.getHeaderField("X-B7-Diagnostics") == "1"
            }
            MemoryTrace.chat(requestId, if (status in 200..299) "http_received" else "http_error", status)
            when (status) {
                in 200..299 -> Unit
                400 -> throw ChatException("Backend rejected the chat request. Check that B7 and the backend are up to date.")
                409 -> throw ChatException("This backend requires the updated on-device memory protocol.")
                422 -> throw ChatException(validationError(connection))
                429 -> throw ChatException("Too many requests. Try again shortly.")
                401 -> throw ChatException("Device identity rejected. Check the backend address.")
                403 -> throw ChatException("Private chat requires HTTPS or explicitly enabled trusted LAN testing.")
                500 -> throw ChatException("Backend could not complete the reply. Try again shortly.")
                503 -> throw ChatException("Backend memory is unavailable. Try again shortly.")
                502 -> throw ChatException(providerError(connection))
                504 -> throw ChatException(if (connection.getHeaderField("X-B7-Provider-Error") != null)
                    providerError(connection) else "Backend timed out. Try again shortly.")
                else -> throw ChatException("Backend error (${connection.responseCode}). Check the backend address.")
            }
            val response = try {
                JSONObject(connection.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() })
            } catch (_: org.json.JSONException) {
                MemoryTrace.chat(requestId, "parse_error", status)
                throw ChatException("Invalid backend response. Check the backend address.")
            }
            val text = response.opt("reply") as? String
            val mode = response.optString("mode")
            if (text.isNullOrBlank() || mode !in listOf("demo", "groq")) {
                MemoryTrace.chat(requestId, "parse_error", status)
                throw ChatException("Invalid backend response. Check the backend address.")
            }
            if (phoneRecords != null) {
                val memory = response.optJSONObject("phone_memory")
                    ?: throw ChatException("Restart the updated backend to use on-device memory.")
                val safeReply = if (text in listOf("Memory saved.", "Permanent memory saved.", "Memory corrected.", "Memory forgotten."))
                    "No memory change was confirmed on this phone." else text
                return ChatReply(safeReply, mode, response.optBoolean("reset_history"), response.optBoolean("history_allowed"),
                    proposals = memory.optJSONArray("proposals"), recallTerms = memory.optJSONArray("recall_terms"))
            }
            val receipt = response.optJSONObject("memory_write")
            val requiresReceipt = text in listOf("Memory saved.", "Permanent memory saved.", "Memory corrected.")
            if (requiresReceipt || (response.has("memory_write") && !response.isNull("memory_write"))) {
                if (receipt == null || receipt.optInt("id", 0) <= 0 || receipt.optInt("level", 0) !in 1..5) {
                    MemoryTrace.chat(requestId, "receipt_error", status)
                    throw ChatException("Backend did not verify the memory save. Restart the updated backend and retry.")
                }
            }
            MemoryTrace.event("chat_reply", response.optJSONObject("memory_diagnostics"), if (response.optJSONObject("memory_write") != null) 1 else 0)
            MemoryTrace.chat(requestId, "reply_parsed", status)
            return ChatReply(text, mode, response.optBoolean("reset_history", false), response.optBoolean("history_allowed", false),
                receipt?.optInt("id"), receipt?.optInt("level"), response.optJSONObject("memory_diagnostics")?.optString("database"))
        } catch (ex: ChatException) {
            throw ex
        } catch (_: SocketTimeoutException) {
            throw ChatException("Request timed out. Try again.")
        } catch (_: IOException) {
            throw ChatException("Cannot reach backend. Check the address and Wi-Fi.")
        } finally {
            connection.disconnect()
        }
    }
}
