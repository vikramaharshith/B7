package com.b7.companion

import java.io.OutputStream
import java.net.HttpURLConnection
import java.net.URL
import org.json.JSONObject

/** Secret bearer authorization; no owner IDs, Groq credentials, or new HTTP dependency. */
object ManagementApi {
    private fun connection(base: String, token: String, path: String, method: String): HttpURLConnection {
        require(token.matches(Regex("[A-Za-z0-9_-]{43}"))) { "Invalid private device credential." }
        if (!ChatApi.privateTransportAllowed(base)) throw ChatException("Use HTTPS for private data. HTTP is limited to trusted private LAN addresses.")
        return (URL(ChatApi.normalizeBaseUrl(base) + path).openConnection() as HttpURLConnection).apply {
            requestMethod = method
            instanceFollowRedirects = false
            connectTimeout = 7000
            readTimeout = 55000
            setRequestProperty("Authorization", "Bearer $token")
            setRequestProperty("Accept", "application/json")
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
        }
    }

    private fun check(c: HttpURLConnection, token: String) {
        if (c.responseCode in 200..299) return
        val detail = try { JSONObject(c.errorStream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: "{}").opt("detail") as? String } catch (_: Exception) { null }
        throw ChatException(detail?.replace(token, "[redacted]")?.take(300) ?: when (c.responseCode) {
            401 -> "Private device authorization failed."
            409 -> "Memory changed. Refresh and retry."
            422 -> "Invalid setting or memory change."
            507 -> "Memory storage is full. No protected memories were evicted."
            else -> "Backend request failed (${c.responseCode})."
        })
    }

    fun request(base: String, token: String, path: String, method: String = "GET", body: JSONObject? = null): JSONObject {
        val c = connection(base, token, path, method)
        try {
            if (body != null) {
                c.doOutput = true
                c.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            }
            check(c, token)
            return try { JSONObject(c.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }) }
            catch (_: org.json.JSONException) { throw ChatException("Invalid backend response. Check the backend address.") }
        } finally { c.disconnect() }
    }

    fun register(base: String, token: String) { request(base, token, "/device/register", "POST", JSONObject()) }

    fun export(base: String, token: String, destination: OutputStream) {
        val c = connection(base, token, "/memory/export", "GET")
        try {
            check(c, token)
            c.inputStream.use { it.copyTo(destination, 8192) }
        } finally { c.disconnect() }
    }

    internal fun migrate(base: String, token: String, store: PhoneMemoryStore): Int {
        val c = connection(base, token, "/memory/migration", "GET")
        try {
            c.setRequestProperty("Accept", "application/x-ndjson")
            check(c, token)
            return c.inputStream.bufferedReader(Charsets.UTF_8).use {
                store.importFrom(it, DeviceIdentity.ownerFingerprint(token))
            }
        } finally { c.disconnect() }
    }
}
