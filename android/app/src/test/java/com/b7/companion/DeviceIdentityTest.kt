package com.b7.companion

import android.content.SharedPreferences
import java.lang.reflect.Proxy
import org.junit.Assert.*
import org.junit.Test

class DeviceIdentityTest {
    private fun preferences(data: MutableMap<String, String>, canCommit: Boolean = true): SharedPreferences {
        var staged: Pair<String, String>? = null
        lateinit var editor: SharedPreferences.Editor
        editor = Proxy.newProxyInstance(SharedPreferences.Editor::class.java.classLoader,
            arrayOf(SharedPreferences.Editor::class.java)) { _, method, args ->
            when (method.name) {
                "putString" -> { staged = (args[0] as String) to (args[1] as String); editor }
                "commit" -> { if (canCommit) staged?.let { data[it.first] = it.second }; canCommit }
                else -> error("Unexpected editor operation")
            }
        } as SharedPreferences.Editor
        return Proxy.newProxyInstance(SharedPreferences::class.java.classLoader,
            arrayOf(SharedPreferences::class.java)) { _, method, args ->
            when (method.name) {
                "getString" -> data[args[0] as String] ?: args[1]
                "edit" -> editor
                else -> error("Unexpected preferences operation")
            }
        } as SharedPreferences
    }

    @Test fun privateIdentityPersistsAndIsScopedToBackend() {
        val data = mutableMapOf<String, String>()
        val first = DeviceIdentity.getOrCreate(preferences(data), "https://example.com")
        assertTrue(first.matches(Regex("[A-Za-z0-9_-]{43}")))
        assertEquals(first, DeviceIdentity.getOrCreate(preferences(data), "https://example.com/"))
        assertNotEquals(first, DeviceIdentity.getOrCreate(preferences(data), "https://other.example.com"))
        assertEquals(2, data.size)
    }

    @Test fun separateInstallationsGetSeparateCapabilities() {
        val a = DeviceIdentity.getOrCreate(preferences(mutableMapOf()), "https://example.com")
        val b = DeviceIdentity.getOrCreate(preferences(mutableMapOf()), "https://example.com")
        assertNotEquals(a, b)
    }

    @Test fun identityIsNotUsedWhenPersistenceFails() {
        val data = mutableMapOf<String, String>()
        assertThrows(ChatException::class.java) {
            DeviceIdentity.getOrCreate(preferences(data, false), "https://example.com")
        }
        assertTrue(data.isEmpty())
    }
}
