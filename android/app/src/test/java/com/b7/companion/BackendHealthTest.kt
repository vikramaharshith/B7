package com.b7.companion

import com.b7.companion.BackendHealth.Result
import java.net.HttpURLConnection
import java.net.URI
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test

class BackendHealthTest {
    private val renderHealth = "https://b7-backend.onrender.com/health"
    private val gateway = "https://gateway.example"
    private val gatewayHealth = "$gateway/health"
    private val healthy = """{"status":"ok","mode":"groq","phone_memory_protocol":1}"""

    @Test fun triggersRenderOnceThenChecksGatewayWithoutAppCredentials() = runBlocking {
        val render = Response(200, healthy, mayReadBody = false)
        val cloudflare = Response(200, healthy)
        val requests = mutableListOf<String>()
        val status = BackendHealth.check(gateway, fetch = { url, probe ->
            requests.add(url.toString())
            probe(if (url.toString() == renderHealth) render else cloudflare)
        })
        assertEquals(HealthStatus.ONLINE, status)
        assertEquals(listOf(renderHealth, gatewayHealth), requests)
        for (connection in listOf(render, cloudflare)) {
            assertEquals("GET", connection.requestMethod)
            assertEquals("application/json", connection.getRequestProperty("Accept"))
            assertEquals(setOf("Accept"), connection.requestProperties.keys)
            assertNull(connection.getRequestProperty("Authorization"))
            assertFalse(connection.doOutput)
            assertFalse(connection.instanceFollowRedirects)
            assertFalse(connection.useCaches)
            assertEquals(7_000, connection.connectTimeout)
            assertEquals(15_000, connection.readTimeout)
        }
    }

    @Test fun retriesColdStartPagesAndErrorsUntilGatewayIsReady() = runBlocking {
        val wakePage = "<html><body>Service waking up ...</body></html>"
        val responses = listOf(
            Response(200, wakePage, "text/html; charset=utf-8", mayReadBody = false),
            Response(200, wakePage, "text/html; charset=utf-8"),
            Response(503),
            Response(524),
            Response(200, healthy),
        ).iterator()
        val waits = mutableListOf<Long>()
        val requests = mutableListOf<String>()
        val status = BackendHealth.check(gateway, { url, probe ->
            requests.add(url.toString())
            probe(responses.next())
        }, { waits.add(it) })
        assertEquals(HealthStatus.ONLINE, status)
        assertEquals(listOf(renderHealth) + List(4) { gatewayHealth }, requests)
        assertEquals(List(3) { 10_000L }, waits)
    }

    @Test fun socketTimeoutResultsHaveFiniteGatewayRetries() = runBlocking {
        val requests = mutableListOf<String>()
        var delays = 0
        val status = BackendHealth.check(gateway, { url, _ ->
            requests.add(url.toString())
            Result.RETRY
        }, { delays++ })
        assertEquals(HealthStatus.UNREACHABLE, status)
        assertEquals(listOf(renderHealth) + List(12) { gatewayHealth }, requests)
        assertEquals(11, delays)
    }

    @Test fun totalDeadlineCancelsAnInFlightGatewayCheck() = runBlocking {
        val requests = mutableListOf<String>()
        var cancelled = false
        val status = BackendHealth.check(gateway, fetch = { url, probe ->
            requests.add(url.toString())
            if (url.toString() == renderHealth) probe(Response(503)) else {
                try {
                    awaitCancellation()
                } finally {
                    cancelled = true
                }
            }
        }, timeoutMs = 100)
        assertEquals(HealthStatus.UNREACHABLE, status)
        assertEquals(listOf(renderHealth, gatewayHealth), requests)
        assertEquals(true, cancelled)
    }

    @Test fun notFoundShowsUnavailableWithoutRetry() = runBlocking {
        for (missing in listOf(renderHealth, gatewayHealth)) {
            val requests = mutableListOf<String>()
            val status = BackendHealth.check(gateway, { url, probe ->
                requests.add(url.toString())
                probe(if (url.toString() == missing) Response(404) else Response(200, healthy))
            }, { error("A missing health route should be reported immediately") })
            assertEquals(HealthStatus.UNAVAILABLE, status)
            assertEquals("Health check unavailable", status.label)
            assertEquals(if (missing == renderHealth) listOf(renderHealth) else listOf(renderHealth, gatewayHealth), requests)
        }
    }

    @Test fun renderHealthCannotOverrideAnIncompatibleGateway() = runBlocking {
        val status = BackendHealth.check(gateway, { url, probe ->
            val body = if (url.toString() == renderHealth) healthy else """{"status":"ok","phone_memory_protocol":2}"""
            probe(Response(200, body))
        }, { error("An incompatible gateway should be reported immediately") })
        assertEquals(HealthStatus.UNAVAILABLE, status)
    }

    @Test fun gatewayCanStillVerifyHealthWhenRenderWarmupTimesOut() = runBlocking {
        val status = BackendHealth.check(gateway, { url, probe ->
            if (url.toString() == renderHealth) Result.RETRY else probe(Response(200, healthy))
        }, { error("A ready gateway needs no retry") })
        assertEquals(HealthStatus.ONLINE, status)
    }

    @Test fun directRenderAddressCannotBeUsedToVerifyReadiness() = runBlocking {
        val status = BackendHealth.check("https://b7-backend.onrender.com", { _, _ ->
            error("The Render origin cannot serve as the gateway")
        })
        assertEquals(HealthStatus.UNAVAILABLE, status)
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
        val status = BackendHealth.check("http://gateway.example", { _, _ -> error("HTTPS required") })
        assertEquals(HealthStatus.UNAVAILABLE, status)
        for (code in listOf(301, 401, 403, 429)) {
            assertEquals(Result.UNAVAILABLE, BackendHealth.probeConnection(Response(code)))
        }
    }

    private class Response(
        private val code: Int,
        private val body: String = "",
        private val mediaType: String? = null,
        private val mayReadBody: Boolean = true,
    ) : HttpURLConnection(URI.create("https://gateway.example/health").toURL()) {
        override fun getResponseCode() = code
        override fun getContentType() = mediaType
        override fun getInputStream() = if (mayReadBody) body.byteInputStream() else error("Render wake body was read")
        override fun connect() = Unit
        override fun disconnect() = Unit
        override fun usingProxy() = false
    }
}
