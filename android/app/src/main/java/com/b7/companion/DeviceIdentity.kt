package com.b7.companion

import android.content.SharedPreferences
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64

/** Private device capability scoped to the backend address; never a Groq key. */
object DeviceIdentity {
    @Synchronized
    fun getOrCreate(prefs: SharedPreferences, backend: String): String {
        val address = ChatApi.normalizeBaseUrl(backend)
        val origin = MessageDigest.getInstance("SHA-256").digest(address.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it.toInt() and 255) }
        val key = "device_memory_identity_$origin"
        val previous = prefs.getString(key, null)
        if (previous != null && previous.matches(Regex("[A-Za-z0-9_-]{43}"))) return previous
        val bytes = ByteArray(32).also { SecureRandom().nextBytes(it) }
        val token = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)
        // Persist before use so a failed write cannot create an unrecoverable memory identity.
        if (!prefs.edit().putString(key, token).commit()) throw ChatException("Could not save this device's memory identity.")
        return token
    }
}
