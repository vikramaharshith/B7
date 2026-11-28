package com.b7.companion

import java.io.File
import java.net.ServerSocket
import java.net.URL
import java.nio.file.Files
import java.util.concurrent.TimeUnit
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Real Android HTTP clients -> separate Uvicorn process -> persistent SQLite. No Groq calls. */
class MemoryEndToEndTest {
    private class Backend : AutoCloseable {
        val directory = generateSequence(File(System.getProperty("user.dir") ?: ".")) { it.parentFile }
            .map { File(it, "backend") }.first { File(it, "app/main.py").isFile }
        val memory = Files.createTempDirectory("b7-memory-audit-").toFile()
        val port = ServerSocket(0).use { it.localPort }
        val url = "http://127.0.0.1:$port"
        private var process: Process? = null
        init { start() }
        fun start() {
            val builder = ProcessBuilder(System.getenv("B7_TEST_PYTHON") ?: "python", "-m", "uvicorn", "app.main:app",
                "--host", "127.0.0.1", "--port", port.toString(), "--no-proxy-headers", "--log-level", "error")
                .directory(directory).redirectErrorStream(true)
                .redirectOutput(ProcessBuilder.Redirect.to(File(if (System.getProperty("os.name").orEmpty().startsWith("Windows")) "NUL" else "/dev/null")))
            builder.environment().apply {
                put("GROQ_API_KEY", ""); put("B7_MEMORY_DIR", memory.absolutePath)
                put("B7_ALLOW_INSECURE_MEMORY_HTTP", "1"); put("B7_MEMORY_DIAGNOSTICS", "1")
            }
            process = builder.start()
            val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
            while (System.nanoTime() < deadline && process!!.isAlive) {
                try {
                    val c = URL("$url/health").openConnection().apply { connectTimeout = 200; readTimeout = 200 }
                    c.getInputStream().use { if (JSONObject(it.bufferedReader().readText()).getString("mode") == "demo") return }
                } catch (_: Exception) { Thread.sleep(50) }
            }
            close()
            error("Local FastAPI test backend could not start; Python with backend dependencies is required.")
        }
        fun stop() {
            process?.destroy()
            if (process?.waitFor(5, TimeUnit.SECONDS) == false) { process?.destroyForcibly(); process?.waitFor(5, TimeUnit.SECONDS) }
        }
        override fun close() { stop() } // Retain isolated temporary data for inspection; never touch user's database.
    }

    @Test fun realChatSaveIsVisibleToManagementAfterBackendRestartAndHistoryClear() {
        Backend().use { server ->
            val prefs = TestPreferences()
            val token = DeviceIdentity.getOrCreate(prefs, server.url)
            val conversation = "chat-" + "a".repeat(32)
            val settings = AppSettings(historyRetention = "off")
            ChatApi.send(server.url, "I use Blender for modeling", emptyList(), deviceToken = token,
                conversationId = conversation, behavior = settings.behaviorJson())
            val saved = ChatApi.send(server.url, "Remember that.", emptyList(), deviceToken = token,
                conversationId = conversation, behavior = settings.behaviorJson())
            assertEquals("Memory saved.", saved.text)
            assertEquals(1, saved.memoryLevel)
            ManagementApi.register(server.url, token)
            val page = ManagementApi.request(server.url, token, "/memory/search", "POST", JSONObject().put("level", 1))
            assertEquals(1, page.getInt("total"))
            assertEquals("I use Blender for modeling", page.getJSONArray("items").getJSONObject(0).getString("text"))
            val diagnostic = ManagementApi.request(server.url, token, "/memory/diagnostics")
            assertEquals(saved.databaseFingerprint, diagnostic.getString("database"))
            server.stop(); server.start()
            HistoryCache.clear(prefs)
            assertEquals(token, DeviceIdentity.getOrCreate(prefs, server.url))
            val listed = ChatApi.send(server.url, "What do you remember about me?", emptyList(), deviceToken = token,
                conversationId = "chat-" + "b".repeat(32), behavior = settings.behaviorJson())
            assertTrue(listed.text.contains("I use Blender for modeling"))
            assertEquals(saved.databaseFingerprint, listed.databaseFingerprint)
            assertNotEquals(diagnostic.getString("instance"), ManagementApi.request(server.url, token, "/memory/diagnostics").getString("instance"))
            val other = "z".repeat(43)
            ManagementApi.register(server.url, other)
            assertEquals(0, ManagementApi.request(server.url, other, "/memory/search", "POST", JSONObject()).getInt("total"))
            val exported = java.io.ByteArrayOutputStream()
            ManagementApi.export(server.url, token, exported)
            assertTrue(exported.toString("UTF-8").contains("Blender"))
        }
    }

    @Test fun realManagementFiveLevelsAndL5ConfirmationArePreserved() {
        Backend().use { server ->
            val token = "q".repeat(43)
            val context = "chat-" + "c".repeat(32)
            fun chat(text: String) = ChatApi.send(server.url, text, emptyList(), deviceToken = token, conversationId = context)
            chat("Always remember this: I prefer paper notebooks")
            ManagementApi.register(server.url, token)
            assertEquals(0, ManagementApi.request(server.url, token, "/memory/search", "POST", JSONObject()).getInt("total"))
            assertEquals(5, chat("Confirm permanent memory").memoryLevel)
            for (level in 1..4) {
                val saved = chat("Remember this: I prefer test choice $level")
                assertEquals(1, saved.memoryLevel)
                val id = saved.memoryId!!
                val detail = ManagementApi.request(server.url, token, "/memory/$id")
                ManagementApi.request(server.url, token, "/memory/$id", "PUT", MemoryActions.level(detail.getInt("revision"), level, false))
            }
            for (level in 1..5) {
                assertEquals(1, ManagementApi.request(server.url, token, "/memory/search", "POST", JSONObject().put("level", level)).getInt("total"))
            }
        }
    }
}
