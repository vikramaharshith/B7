package com.b7.companion

import java.io.IOException
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import javax.net.ssl.SSLException
import kotlin.coroutines.resume
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONException
import org.json.JSONObject

internal enum class HealthStatus(val label: String) {
    IDLE(""), WAKING("Waking…"), ONLINE("Online"),
    UNREACHABLE("Couldn't connect"), UNAVAILABLE("Health check unavailable"),
}

internal object BackendHealth {
    private const val WAKE_WINDOW_MS = 95_000L
    private const val RETRY_DELAY_MS = 10_000L
    private const val MAX_ATTEMPTS = 10
    private const val MAX_BODY_BYTES = 4096

    internal enum class Result { ONLINE, RETRY, UNREACHABLE, UNAVAILABLE }

    // The caller supplies a URL normalized by ChatApi. This probe uses HTTPS only.
    suspend fun check(
        baseUrl: String,
        probe: suspend (URL) -> Result = { request(it) },
        wait: suspend (Long) -> Unit = { delay(it) },
    ): HealthStatus {
        if (!baseUrl.startsWith("https://")) return HealthStatus.UNAVAILABLE
        val url = URI.create("$baseUrl/health").toURL()
        return withTimeoutOrNull(WAKE_WINDOW_MS) {
            repeat(MAX_ATTEMPTS) { attempt ->
                when (probe(url)) {
                    Result.ONLINE -> return@withTimeoutOrNull HealthStatus.ONLINE
                    Result.UNAVAILABLE -> return@withTimeoutOrNull HealthStatus.UNAVAILABLE
                    Result.UNREACHABLE -> return@withTimeoutOrNull HealthStatus.UNREACHABLE
                    Result.RETRY -> if (attempt < MAX_ATTEMPTS - 1) wait(RETRY_DELAY_MS)
                }
            }
            HealthStatus.UNREACHABLE
        } ?: HealthStatus.UNREACHABLE
    }

    private suspend fun request(url: URL): Result = withContext(Dispatchers.IO) {
        suspendCancellableCoroutine { continuation ->
            val result = try {
                val connection = url.openConnection() as HttpURLConnection
                continuation.invokeOnCancellation { connection.disconnect() }
                try {
                    if (!continuation.isActive) return@suspendCancellableCoroutine
                    probeConnection(connection)
                } finally {
                    connection.disconnect()
                }
            } catch (_: SSLException) {
                Result.UNREACHABLE
            } catch (_: IOException) {
                Result.RETRY
            }
            continuation.resume(result)
        }
    }

    internal fun probeConnection(connection: HttpURLConnection): Result {
        connection.requestMethod = "GET"
        connection.instanceFollowRedirects = false
        connection.useCaches = false
        connection.connectTimeout = 7_000
        connection.readTimeout = 15_000
        connection.setRequestProperty("Accept", "application/json")
        val status = connection.responseCode
        if (status == 408 || status in 500..599) return Result.RETRY
        if (status != 200) return Result.UNAVAILABLE
        return connection.inputStream.use { stream ->
            val bytes = ByteArray(MAX_BODY_BYTES + 1)
            var size = 0
            while (size < bytes.size) {
                val count = stream.read(bytes, size, bytes.size - size)
                if (count < 0) break
                size += count
            }
            if (size > MAX_BODY_BYTES) return Result.UNAVAILABLE
            val response = try {
                JSONObject(String(bytes, 0, size, Charsets.UTF_8))
            } catch (_: JSONException) {
                return Result.UNAVAILABLE
            }
            if (response.opt("status") == "ok" && response.opt("phone_memory_protocol") == 1) {
                Result.ONLINE
            } else {
                Result.UNAVAILABLE
            }
        }
    }
}
