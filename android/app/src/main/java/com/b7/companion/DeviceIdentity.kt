package com.b7.companion

import android.content.SharedPreferences
import java.net.URI
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64

/** Private device capability scoped to the backend address; never a Groq key. */
object DeviceIdentity {
    private val tokenPattern = Regex("[A-Za-z0-9_-]{43}")

    private fun sha256(value: String): String =
        MessageDigest.getInstance("SHA-256").digest(value.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it.toInt() and 255) }

    private fun key(address: String) = "device_memory_identity_${sha256(address)}"

    private fun persist(prefs: SharedPreferences, key: String, token: String) {
        // Persist before use so a failed write cannot create an unrecoverable identity.
        if (!prefs.edit().putString(key, token).commit()) throw ChatException("Could not save this device's memory identity.")
    }

    @Synchronized
    fun getOrCreate(prefs: SharedPreferences, backend: String): String {
        val key = key(ChatApi.normalizeBaseUrl(backend))
        val previous = prefs.getString(key, null)
        if (previous != null && previous.matches(tokenPattern)) return previous
        val bytes = ByteArray(32).also { SecureRandom().nextBytes(it) }
        val token = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)
        persist(prefs, key, token)
        return token
    }

    /** Generates the server's enrollment fingerprint without sending or displaying the capability. */
    @Synchronized
    fun prepareCloud(prefs: SharedPreferences, backend: String, copyFrom: String? = null): String {
        val address = ChatApi.normalizeBaseUrl(backend)
        val uri = URI(address)
        require(uri.scheme == "https" && uri.port == -1 && uri.rawPath.isEmpty()) {
            "Enter the HTTPS backend origin without a port or path."
        }
        val target = key(address)
        val token = if (copyFrom == null) {
            getOrCreate(prefs, address)
        } else {
            val source = prefs.getString(key(ChatApi.normalizeBaseUrl(copyFrom)), null)
                ?.takeIf { it.matches(tokenPattern) }
                ?: throw ChatException("The current backend has no saved device identity.")
            val previous = prefs.getString(target, null)
            if (previous != null && previous != source) {
                throw ChatException("This HTTPS address already has a different device identity.")
            }
            if (previous == null) persist(prefs, target, source)
            source
        }
        return ownerFingerprint(token)
    }

    internal fun ownerFingerprint(token: String) = sha256("B7-device-memory-v1\u0000$token")

    internal fun containsCapability(prefs: SharedPreferences, text: String): Boolean = prefs.all.any { (key, value) ->
        key.startsWith("device_memory_identity_") && value is String && value.matches(tokenPattern) && value in text
    }
}
