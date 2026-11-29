package com.b7.companion

import java.io.EOFException
import java.io.InputStream
import java.io.File
import java.net.InetAddress
import java.net.ServerSocket
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference
import kotlin.concurrent.thread
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class ChatApiTest {
    @Test fun dictatedDraftCanBeEditedAndOnlyExplicitSubmitSendsIt() {
        withBackend(200, """{"reply":"Hello there.","mode":"groq","history_allowed":true}""", "a".repeat(43)) { url, received ->
            withChatState(url) { chat, prefs, complete ->
                val spoken = mutableListOf<String>()
                chat.onCompletedAiReply = { spoken += it }
                // Use the same fixed authenticated credential expected by the test origin.
                DeviceIdentity.getOrCreate(prefs, url)
                val key = prefs.all.keys.single { it.startsWith("device_memory_identity_") }
                prefs.edit().putString(key, "a".repeat(43)).apply()
                val session = DictationSession()
                session.tap(true, true)
                session.complete(chat.message, "Hello word")?.let { chat.message = it }
                assertEquals("", received())
                assertTrue(chat.lines.isEmpty())
                chat.message = "Hello world"
                chat.submit(url, awake = true)
                complete()
                assertEquals("Hello world", JSONObject(received()).getString("message"))
                assertEquals(listOf("Hello there."), spoken)
                chat.switchBackend("https://another.example")
                chat.switchBackend(url)
                assertEquals(listOf("Hello there."), spoken)
            }
        }
    }

    @Test fun phoneProposalsAreNeverTreatedAsServerReceipts() {
        val response = """{"reply":"Memory saved.","mode":"groq","memory_write":{"id":7,"level":5},"phone_memory":{"proposals":[],"recall_terms":["intarsia"]}}"""
        withBackend(200, response) { url, received ->
            val reply = ChatApi.send(url, "I like mosaic woodwork.", emptyList(),
                deviceToken = "a".repeat(43), conversationId = "chat-" + "1".repeat(32),
                phoneRecords = org.json.JSONArray(), phoneWrites = false)
            assertNull(reply.memoryLevel)
            assertEquals("No memory change was confirmed on this phone.", reply.text)
            assertEquals("intarsia", reply.recallTerms?.getString(0))
            assertFalse(JSONObject(received()).getJSONObject("phone_memory").getBoolean("allow_writes"))
        }
    }
    private fun withChatState(url: String, test: (ChatState, TestPreferences, () -> Unit) -> Unit) {
        val main = LinkedBlockingQueue<Runnable>()
        val worker = Executors.newSingleThreadExecutor()
        val releaseWorker = CountDownLatch(1)
        worker.execute { check(releaseWorker.await(8, TimeUnit.SECONDS)) }
        val prefs = TestPreferences()
        prefs.edit().putString("backend_url", url).apply()
        AppSettings(historyRetention = "24h").save(prefs)
        val state = ChatState(worker) { main.add(it) }
        state.configureDevice(prefs)
        try {
            test(state, prefs, {
                releaseWorker.countDown()
                checkNotNull(main.poll(8, TimeUnit.SECONDS)) { "No chat completion" }.run()
            })
        } finally {
            releaseWorker.countDown()
            worker.shutdownNow()
        }
    }

    @Test fun storagePrivacyClearDuringSendCannotRestoreConversation() {
        val response = """{"reply":"Old context","mode":"groq","history_allowed":true}"""
        withBackend(200, response) { url, _ ->
            withChatState(url) { state, prefs, complete ->
                state.message = "Question"
                state.submit(url, awake = true)
                state.clearHistory()
                complete()
                assertEquals("Question", state.message)
                assertTrue(state.lines.single().failed)
                assertFalse(state.busy)
                assertNull(HistoryCache.load(prefs, url, "24h", System.currentTimeMillis()))
            }
        }
    }

    @Test fun switchingBackendsSnapshotsConversationAndKeepsOriginalDraft() {
        withBackend(200, """{"reply":"Old origin reply","mode":"groq","history_allowed":true}""") { url, received ->
            withChatState(url) { state, prefs, complete ->
                val other = "https://other.example"
                val now = System.currentTimeMillis()
                val original = "chat-" + "a".repeat(32)
                val otherContext = "chat-" + "b".repeat(32)
                val history = listOf(HistoryTurn(ChatMessage("user", "Question"), now, true),
                    HistoryTurn(ChatMessage("assistant", "Answer"), now, true))
                HistoryCache.save(prefs, url, "24h", original, history, now)
                HistoryCache.save(prefs, other, "24h", otherContext, history, now)
                state.switchBackend(other)
                state.switchBackend(url)
                state.message = "Private draft for the first backend"
                state.submit(url, awake = true)
                state.switchBackend(other)
                assertTrue(state.message.isEmpty())
                complete()
                assertEquals(original, JSONObject(received()).getString("conversation_id"))
                assertEquals(2, state.lines.size)
                state.switchBackend(url)
                assertEquals("Private draft for the first backend", state.message)
                assertFalse(state.busy)
            }
        }
    }

    @Test fun providerCooldownKeepsEditableDraftAndNoFailedHistory() {
        withBackend(502, "{}", responseHeaders = mapOf("X-B7-Provider-Error" to "rate_limit", "Retry-After" to "7")) { url, _ ->
            withChatState(url) { state, prefs, complete ->
                state.message = "Keep this draft"
                state.submit(url, awake = true)
                complete()
                assertEquals("Keep this draft", state.message)
                assertTrue(state.lines.single().failed)
                assertTrue(state.error.contains("7s"))
                assertNull(HistoryCache.load(prefs, url, "24h", System.currentTimeMillis()))
            }
        }
    }

    @Test fun transportRejectionExplainsHttpsWithoutExposingBackendDetail() {
        withBackend(403, """{"detail":"Private response data"}""") { url, _ ->
            val failure = assertThrows(ChatException::class.java) { ChatApi.send(url, "Hi", emptyList()) }
            assertTrue(failure.message.orEmpty().contains("requires HTTPS"))
            assertFalse(failure.message.orEmpty().contains("Private response data"))
        }
    }

    @Test fun correctionReceiptRemainsValidWhenHistoryIsReset() {
        withBackend(200, """{"reply":"Memory corrected.","mode":"groq","reset_history":true,"memory_write":{"id":7,"level":1}}""") { url, _ ->
            val reply = ChatApi.send(url, "Actually, my favorite binding is Japanese.", emptyList())
            assertTrue(reply.resetHistory)
            assertEquals(7, reply.memoryId)
        }
        listOf("null", "{}", "42").forEach { receipt ->
            withBackend(200, """{"reply":"Hello","mode":"groq","memory_write":$receipt}""") { url, _ ->
                if (receipt == "null") assertNull(ChatApi.send(url, "Hi", emptyList()).memoryId)
                else assertThrows(ChatException::class.java) { ChatApi.send(url, "Hi", emptyList()) }
            }
        }
    }
    @Test fun unverifiedServerSaveAcknowledgmentIsNotAccepted() {
        withBackend(200, """{"reply":"Memory saved.","mode":"demo"}""") { url, _ ->
            val failure = assertThrows(ChatException::class.java) { ChatApi.send(url, "Remember this: I prefer tea", emptyList()) }
            assertTrue(failure.message.orEmpty().contains("did not verify"))
        }
        withBackend(200, """{"reply":"Memory saved.","mode":"demo","memory_write":{"id":12,"level":1}}""") { url, _ ->
            val reply = ChatApi.send(url, "Remember this: I prefer tea", emptyList())
            assertEquals(12, reply.memoryId)
            assertEquals(1, reply.memoryLevel)
        }
    }
    private fun assertJsonEquals(expected: JSONObject, actual: JSONObject) {
        assertEquals(expected.keys().asSequence().toSet(), actual.keys().asSequence().toSet())
        expected.keys().forEach { key ->
            val value = expected.get(key)
            when (value) {
                is JSONObject -> assertJsonEquals(value, actual.getJSONObject(key))
                is org.json.JSONArray -> assertEquals(value.toString(), actual.getJSONArray(key).toString())
                else -> assertEquals(value, actual.get(key))
            }
        }
    }
    @Test fun fullAndroidPayloadMatchesFastApiRegressionFixture() {
        val fixture = generateSequence(File(System.getProperty("user.dir"))) { it.parentFile }
            .map { File(it, "backend/tests/fixtures/android_chat.json") }.first { it.isFile }
        withBackend(200, """{"reply":"Hello","mode":"demo"}""", "a".repeat(43)) { url, received ->
            ChatApi.send(url, "Hello", emptyList(), deviceToken = "a".repeat(43),
                conversationId = "chat-" + "b".repeat(32), behavior = AppSettings().behaviorJson())
            assertJsonEquals(JSONObject(fixture.readText()), JSONObject(received()))
        }
    }

    @Test fun phoneMemoryPayloadMatchesFastApiWithWritesEnabledAndDisabled() {
        val fixture = generateSequence(File(System.getProperty("user.dir"))) { it.parentFile }
            .map { File(it, "backend/tests/fixtures/android_phone_chat.json") }.first { it.isFile }
        for (allowWrites in listOf(true, false)) {
            val expected = JSONObject(fixture.readText())
            val records = if (allowWrites) org.json.JSONArray().put(JSONObject()
                .put("id", 7).put("revision", 2).put("text", "I make small sculptures from driftwood.")
                .put("category", "project").put("level", 3)) else org.json.JSONArray()
            if (!allowWrites) {
                expected.getJSONObject("phone_memory").put("records", org.json.JSONArray()).put("allow_writes", false)
            }
            val token = "a".repeat(43)
            val response = """{"reply":"A reply","mode":"demo","phone_memory":{"proposals":[],"recall_terms":[]}}"""
            withBackend(200, response, token) { url, received ->
                val reply = ChatApi.send(url, "What do I make from driftwood?",
                    listOf(ChatMessage("user", "Hello"), ChatMessage("assistant", "Hi")),
                    deviceToken = token, conversationId = "chat-" + "b".repeat(32),
                    behavior = AppSettings().behaviorJson(), phoneRecords = records, phoneWrites = allowWrites)
                assertJsonEquals(expected, JSONObject(received()))
                assertFalse(received().contains(token))
                assertEquals("A reply", reply.text)
                assertNull(reply.memoryId)
            }
        }
    }

    @Test fun validationErrorsIdentifyFieldsWithoutExposingInputs() {
        val cases = listOf(
            """{"detail":[{"loc":["body","behavior","verbosity"],"type":"literal_error","msg":"private server text","input":"private input"}]}""" to "behavior.verbosity: unsupported option",
            """{"detail":[{"loc":["body","conversation_id"],"type":"string_pattern_mismatch"}]}""" to "conversation_id: invalid format",
            """{"detail":[{"loc":["body","personality","humor"],"type":"int_type"}]}""" to "personality.humor: invalid value type",
            """{"detail":[{"loc":["body","history",0,"role"],"type":"literal_error"}]}""" to "history.role: unsupported option",
            """{"detail":[{"loc":["body","message"],"type":"string_too_long"}]}""" to "message: use 1–8,000 characters",
            """{"detail":"Memory-enabled chat requires a conversation ID."}""" to "requires a conversation ID",
            """{"detail":[{"loc":["body","private field"],"type":"extra_forbidden","input":"private input"}]}""" to "request: unsupported field"
        )
        cases.forEach { (body, expected) ->
            withBackend(422, body) { url, _ ->
                val error = assertThrows(ChatException::class.java) { ChatApi.send(url, "Hello", emptyList()) }
                assertTrue(error.message.orEmpty(), error.message.orEmpty().contains(expected))
                assertFalse(error.message.orEmpty().contains("private"))
                if (!expected.startsWith("message:")) assertFalse(error.message.orEmpty().contains("8,000"))
            }
        }
    }
    private fun withBackend(status: Int, body: String, expectedDeviceToken: String? = null,
                            responseHeaders: Map<String, String> = emptyMap(), test: (String, () -> String) -> Unit) {
        val received = AtomicReference("")
        val failure = AtomicReference<Throwable?>()
        val server = ServerSocket(0, 1, InetAddress.getByName("127.0.0.1"))
        server.soTimeout = 7000
        val worker = thread(isDaemon = true, name = "b7-test-backend") {
            try {
                server.accept().use { socket ->
                    socket.soTimeout = 7000
                    val input = socket.getInputStream().buffered()
                    assertEquals("POST /chat HTTP/1.1", headerLine(input))
                    val headers = mutableMapOf<String, String>()
                    while (true) {
                        val line = headerLine(input)
                        if (line.isEmpty()) break
                        headers[line.substringBefore(':').lowercase()] = line.substringAfter(':').trim()
                    }
                    assertTrue(headers.getValue("content-type").contains("application/json"))
                    if (expectedDeviceToken != null) assertEquals(expectedDeviceToken, headers["x-b7-device-token"])
                    val request = ByteArray(headers.getValue("content-length").toInt())
                    var offset = 0
                    while (offset < request.size) {
                        val count = input.read(request, offset, request.size - offset)
                        if (count < 0) throw EOFException("Incomplete request body")
                        offset += count
                    }
                    received.set(String(request, Charsets.UTF_8))
                    val bytes = body.toByteArray(Charsets.UTF_8)
                    val output = socket.getOutputStream()
                    val extraHeaders = responseHeaders.entries.joinToString("") { "${it.key}: ${it.value}\r\n" }
                    output.write(("HTTP/1.1 $status Test\r\nContent-Type: application/json\r\n" + extraHeaders +
                        "Content-Length: ${bytes.size}\r\nConnection: close\r\n\r\n").toByteArray(Charsets.US_ASCII))
                    output.write(bytes)
                    output.flush()
                }
            } catch (ex: Throwable) {
                if (!server.isClosed) failure.set(ex)
            }
        }
        try { test("http://127.0.0.1:${server.localPort}") { received.get() } }
        finally {
            server.close()
            worker.join(8000)
            assertFalse("Test server did not stop", worker.isAlive)
            failure.get()?.let { throw it }
        }
    }

    private fun headerLine(input: InputStream): String {
        val line = StringBuilder()
        while (true) {
            val next = input.read()
            if (next < 0) throw EOFException("Incomplete request headers")
            if (next == 10) return line.toString().trimEnd('\r')
            check(line.length < 8192) { "Request header too long" }
            line.append(next.toChar())
        }
    }

    @Test fun sendsUtf8AndBoundedHistory() {
        withBackend(200, """{"reply":"Hello ✨","mode":"demo"}""") { url, received ->
            val history = (1..10).map { ChatMessage(if (it % 2 == 1) "user" else "assistant", "$it") }
            assertEquals(ChatReply("Hello ✨", "demo"), ChatApi.send(" $url/ ", "Hi 🌙", history))
            val payload = JSONObject(received())
            assertEquals("Hi 🌙", payload.getString("message"))
            assertEquals(8, payload.getJSONArray("history").length())
            assertEquals("3", payload.getJSONArray("history").getJSONObject(0).getString("content"))
            assertEquals("user", payload.getJSONArray("history").getJSONObject(0).getString("role"))
            assertEquals(PersonalityPreferences().toJson().toString(), payload.getJSONObject("personality").toString())
        }
    }

    @Test fun sendsCustomPersonalityAndBoundsLongExplanationHistory() {
        withBackend(200, """{"reply":"Next reply","mode":"groq"}""") { url, received ->
            val settings = PersonalityPreferences(4, 0, 2, 4, "detailed")
            val longReply = "\uD83C\uDF19".repeat(8001)
            ChatApi.send(url, "Continue", listOf(ChatMessage("assistant", longReply)), settings)
            val payload = JSONObject(received())
            val tone = payload.getJSONObject("personality")
            assertEquals(4, tone.getInt("humor"))
            assertEquals(0, tone.getInt("sarcasm"))
            assertEquals(2, tone.getInt("friendliness"))
            assertEquals(4, tone.getInt("directness"))
            assertEquals("detailed", tone.getString("response_length"))
            val bounded = payload.getJSONArray("history").getJSONObject(0).getString("content")
            assertEquals(8000, bounded.codePointCount(0, bounded.length))
            assertEquals("\uD83C\uDF19".repeat(8000), bounded)
        }
    }

    @Test fun personalityRejectsOutOfRangeSettings() {
        assertThrows(IllegalArgumentException::class.java) { PersonalityPreferences(humor = -1) }
        assertThrows(IllegalArgumentException::class.java) { PersonalityPreferences(sarcasm = 5) }
        assertThrows(IllegalArgumentException::class.java) { PersonalityPreferences(friendliness = 5) }
        assertThrows(IllegalArgumentException::class.java) { PersonalityPreferences(directness = -1) }
        assertThrows(IllegalArgumentException::class.java) { PersonalityPreferences(responseLength = "invalid") }
    }

    @Test fun deviceIdentityUsesHeaderAndConversationIdAndReadsPrivacyReset() {
        val token = "a".repeat(43)
        val context = "chat-" + "b".repeat(32)
        withBackend(200, """{"reply":"Memory forgotten.","mode":"demo","reset_history":true}""", token) { url, received ->
            val reply = ChatApi.send(url, "Forget chess", emptyList(), deviceToken = token, conversationId = context)
            assertTrue(reply.resetHistory)
            val payload = JSONObject(received())
            assertEquals(context, payload.getString("conversation_id"))
            assertFalse(received().contains(token))
        }
    }

    @Test fun parsesGroqReply() {
        withBackend(200, """{"reply":"Real reply","mode":"groq"}""") { url, _ ->
            assertEquals(ChatReply("Real reply", "groq"), ChatApi.send(url, "Hi", emptyList()))
        }
    }

    @Test fun rejectsInvalidBackendAddresses() {
        listOf("", "localhost:8000", "ftp://host", "http://user:secret@host", "http://host?key=secret",
            "http://host#fragment", "http://host:99999", "http://host:0").forEach { url ->
            assertThrows(IllegalArgumentException::class.java) { ChatApi.normalizeBaseUrl(url) }
        }
        assertEquals("http://192.168.1.2:8000", ChatApi.normalizeBaseUrl(" http://192.168.1.2:8000/ "))
        assertEquals("https://example.com/api", ChatApi.normalizeBaseUrl("https://example.com/api/"))
    }

    @Test fun backendErrorsDoNotExposeResponseBody() {
        listOf(422, 429, 500, 502, 503, 504).forEach { status ->
            withBackend(status, "private server details") { url, _ ->
                val error = assertThrows(ChatException::class.java) { ChatApi.send(url, "Hi", emptyList()) }
                assertFalse(error.message.orEmpty().contains("private"))
                assertTrue(error.message.orEmpty().isNotBlank())
            }
        }
    }

    @Test fun providerFailuresShowOnlySafeCategoriesAndRetryDelay() {
        val cases = listOf("rate_limit" to "Try again in 120s", "timeout" to "timed out",
            "completion_limit" to "generation limit", "structured_json" to "invalid response",
            "network" to "could not reach", "response_json" to "invalid response",
            "response_schema" to "invalid response", "structured_rejected" to "invalid response",
            "private header" to "unavailable")
        cases.forEach { (code, expected) ->
            withBackend(502, "Memory saved. private upstream body", responseHeaders = mapOf(
                "X-B7-Provider-Error" to code, "Retry-After" to "120")) { url, _ ->
                val error = assertThrows(ChatException::class.java) { ChatApi.send(url, "Hi", emptyList()) }
                assertTrue(error.message.orEmpty().contains(expected))
                assertTrue(error.message.orEmpty().contains("No memory save was confirmed"))
                assertFalse(error.message.orEmpty().contains("private"))
                assertFalse(error.message.orEmpty().contains("Memory saved."))
            }
        }
        withBackend(502, "private body", responseHeaders = mapOf(
            "X-B7-Provider-Error" to "rate_limit", "Retry-After" to "private-header")) { url, _ ->
            val error = assertThrows(ChatException::class.java) { ChatApi.send(url, "Hi", emptyList()) }
            assertFalse(error.message.orEmpty().contains("private"))
            assertTrue(error.message.orEmpty().contains("rate limit"))
        }
    }

    @Test fun malformedRepliesAreActionable() {
        listOf("not JSON", "{}", """{"reply":" ","mode":"demo"}""",
            """{"reply":123,"mode":"groq"}""", """{"reply":"hi","mode":"unknown"}""").forEach { body ->
            withBackend(200, body) { url, _ ->
                val error = assertThrows(ChatException::class.java) { ChatApi.send(url, "Hi", emptyList()) }
                assertTrue(error.message.orEmpty().contains("Invalid backend response"))
            }
        }
    }

    @Test fun draftAndHistoryStayScopedAcrossBackendSwitchAndRestart() {
        val first = "http://127.0.0.1:9"
        val second = "https://other.example"
        val prefs = TestPreferences()
        val now = System.currentTimeMillis()
        val context = "chat-" + "c".repeat(32)
        val turns = listOf(HistoryTurn(ChatMessage("user", "Question"), now, true),
            HistoryTurn(ChatMessage("assistant", "Answer"), now, true))
        prefs.edit().putString("backend_url", first).apply()
        AppSettings(historyRetention = "24h").save(prefs)
        HistoryCache.setDraftRetention(prefs, true)
        HistoryCache.save(prefs, first, "24h", context, turns, now)
        val worker = Executors.newSingleThreadExecutor()
        try {
            val state = ChatState(worker) { }
            state.configureDevice(prefs)
            assertEquals(listOf("You", "B7"), state.lines.map { it.speaker })
            assertEquals("Answer", state.lines.last().text)
            state.message = "Unsent note"
            state.persistDraft()
            assertEquals("Answer", state.lines.last().text)
            state.switchBackend(second)
            assertTrue(state.lines.isEmpty())
            assertTrue(state.message.isEmpty())
            state.message = "Other backend draft"
            state.persistDraft()
            state.switchBackend(first)
            assertEquals("Unsent note", state.message)
            assertEquals("Answer", state.lines.last().text)
            assertEquals("Other backend draft", HistoryCache.loadDraft(prefs, second, "24h", System.currentTimeMillis()))

            val restarted = ChatState(worker) { }
            restarted.configureDevice(prefs)
            assertEquals("Unsent note", restarted.message)
            assertEquals("Answer", restarted.lines.last().text)
            restarted.switchBackend(second)
            assertEquals("Other backend draft", restarted.message)
            assertTrue(restarted.lines.isEmpty())
        } finally {
            worker.shutdownNow()
        }
    }
}
