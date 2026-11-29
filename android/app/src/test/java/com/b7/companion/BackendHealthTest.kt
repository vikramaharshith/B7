package com.b7.companion

import com.b7.companion.BackendHealth.Result
import java.net.HttpURLConnection
import java.net.URI
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test

class BackendHealthTest {
    private val gateway = "https://gateway.example"
    private val healthy = """{"status":"ok","mode":"groq","phone_memory_protocol":1}"""

    @Test fun checksConfiguredHealthRouteWithoutAppCredentials() = runBlocking {
        val connection = Response(200, healthy)
        val status = BackendHealth.check(gateway, probe = { url ->
            assertEquals("$gateway/health", url.toString())
            BackendHealth.probeConnection(connection)
        })
        assertEquals(HealthStatus.ONLINE, status)
        assertEquals("GET", connection.requestMethod)
        assertEquals("application/json", connection.getRequestProperty("Accept"))
        assertEquals(setOf("Accept"), connection.requestProperties.keys)
        assertNull(connection.getRequestProperty("Authorization"))
        assertFalse(connection.doOutput)
        assertFalse(connection.instanceFollowRedirects)
        assertFalse(connection.useCaches)
    }

    @Test fun retriesColdStartErrorsThenVerifiesHealth() = runBlocking {
        val responses = listOf(Response(503), Response(524), Response(200, healthy)).iterator()
        val waits = mutableListOf<Long>()
        val status = BackendHealth.check(gateway, { BackendHealth.probeConnection(responses.next()) }, { waits.add(it) })
        assertEquals(HealthStatus.ONLINE, status)
        assertEquals(listOf(10_000L, 10_000L), waits)
    }

    @Test fun repeatedConnectivityFailuresHaveFiniteRetries() = runBlocking {
        var calls = 0
        var delays = 0
        val status = BackendHealth.check(gateway, { calls++; Result.RETRY }, { delays++ })
        assertEquals(HealthStatus.UNREACHABLE, status)
        assertEquals(10, calls)
        assertEquals(9, delays)
    }

    @Test fun notFoundShowsUnavailableWithoutRetry() = runBlocking {
        val status = BackendHealth.check(gateway, { BackendHealth.probeConnection(Response(404)) }, {
            error("A missing health route should be reported immediately")
        })
        assertEquals(HealthStatus.UNAVAILABLE, status)
        assertEquals("Health check unavailable", status.label)
    }

    @Test fun requiresMatchingStatusAndIntegerProtocol() {
        for (body in listOf(
            """{"status":"ok"}""",
            healthy.replace(":1", ":2"),
            healthy.replace(":1", ":\"1\""),
            healthy.replace("\"ok\"", "\"degraded\""),
            "<html>Gateway response</html>",
            healthy + " ".repeat(4096),
        )) {
            assertEquals(Result.UNAVAILABLE, BackendHealth.probeConnection(Response(200, body)))
        }
    }

    @Test fun doesNotProbeCleartextAddressesOrRetryRedirectsAndRateLimits() = runBlocking {
        val status = BackendHealth.check("http://gateway.example", { error("HTTPS required") })
        assertEquals(HealthStatus.UNAVAILABLE, status)
        for (code in listOf(301, 401, 403, 429)) {
            assertEquals(Result.UNAVAILABLE, BackendHealth.probeConnection(Response(code)))
        }
    }

    private class Response(private val code: Int, private val body: String = "") :
        HttpURLConnection(URI.create("https://gateway.example/health").toURL()) {
        override fun getResponseCode() = code
        override fun getInputStream() = body.byteInputStream()
        override fun connect() = Unit
        override fun disconnect() = Unit
        override fun usingProxy() = false
    }
}
