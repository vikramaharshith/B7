package com.b7.companion

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import java.io.StringWriter
import java.security.KeyStore
import java.time.Instant
import java.util.UUID
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class PhoneMemoryStoreTest {
    private val context get() = InstrumentationRegistry.getInstrumentation().targetContext
    private val fixture = "I make miniature book nooks."

    private fun withStore(test: (String) -> Unit) {
        val name = "b7-phase5a-test-" + UUID.randomUUID()
        try { test(name) } finally {
            listOf(".sqlite3", ".sqlite3-journal").forEach { File(context.noBackupFilesDir, name + it).delete() }
            val keys = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            listOf("-aes", "-hmac").forEach { keys.deleteEntry(name + it) }
        }
    }

    @Test fun encryptedPersistenceRetrievalAndIsolation() = withStore { name ->
        val id = PhoneMemoryStore(context, name).use { store ->
            store.rememberExplicit(fixture, "fact", "turn-a", false).getInt("id")
        }
        val db = File(context.noBackupFilesDir, "$name.sqlite3")
        assertFalse(db.readBytes().toString(Charsets.ISO_8859_1).contains("miniature book nooks"))
        PhoneMemoryStore(context, name).use {
            assertEquals(fixture, it.detail(id).getString("text"))
            assertEquals(1, it.context("What miniature books do I make?", "z".repeat(43)).length())
            assertEquals(0, it.context("What is the weather?", "z".repeat(43)).length())
        }
        withStore { other ->
            // A second namespace cannot read copied bytes using a new install's keys.
            val destination = File(context.noBackupFilesDir, "$other.sqlite3")
            db.copyTo(destination)
            assertTrue(runCatching { PhoneMemoryStore(context, other).close() }.isFailure)
        }
    }

    @Test fun recurrenceReinforcesOneRecordAndPermanentRequiresConfirmation() = withStore { name ->
        var now = Instant.parse("2025-01-01T12:00:00Z")
        PhoneMemoryStore(context, name, clock = { now }).use { store ->
            val initial = store.rememberExplicit(fixture, "fact", "turn-a", false)
            now = now.plusSeconds(3600)
            assertEquals(1, store.rememberExplicit(fixture, "fact", "same-day", false).getInt("level"))
            now = now.plusSeconds(12 * 3600)
            assertEquals(1, store.rememberExplicit(fixture, "fact", "turn-a", false).getInt("level"))
            val recurring = store.rememberExplicit(fixture, "fact", "turn-b", false)
            assertEquals(initial.getInt("id"), recurring.getInt("id"))
            assertEquals(2, recurring.getInt("level"))
            now = now.plusSeconds(24 * 3600 - 60)
            assertEquals(2, store.rememberExplicit(fixture, "fact", "turn-c", false).getInt("level"))
            val commands = PhoneMemoryCommands()
            commands.noteTurn("turn-d", fixture)
            assertNull(commands.handle(store, "turn-d", "Always remember that.")?.memoryLevel)
            assertEquals(5, commands.handle(store, "turn-d", "Confirm")?.memoryLevel ?: -1)
            now = now.plusSeconds(1000 * 86400L)
            assertEquals(5, store.detail(initial.getInt("id")).getInt("level"))
            assertTrue(runCatching { store.manage("/memory/" + initial.getInt("id"), "DELETE",
                MemoryActions.delete(store.detail(initial.getInt("id")).getInt("revision"), false)) }.isFailure)
        }
    }

    @Test fun migrationChecksOwnerAndRollsBackPartialOrDuplicateImports() = withStore { name ->
        val owner = "a".repeat(64)
        val writer = StringWriter()
        withStore { source ->
            PhoneMemoryStore(context, source).use {
                it.rememberExplicit(fixture, "fact", "legacy", true)
                it.writeExport(writer, backup = true)
            }
        }
        val lines = writer.toString().trimEnd().lines().toMutableList()
        lines[0] = JSONObject(lines[0]).put("owner", owner).removePortable().toString()
        PhoneMemoryStore(context, name).use { store ->
            assertTrue(runCatching { store.importFrom(lines.joinToString("\n").reader().buffered(), "b".repeat(64)) }.isFailure)
            assertTrue(runCatching { store.importFrom(lines.dropLast(1).joinToString("\n").reader().buffered(), owner) }.isFailure)
            assertEquals(0, store.page(null, "", 0).getJSONObject("page").getInt("total"))
            assertEquals(1, store.importFrom(lines.joinToString("\n").reader().buffered(), owner))
            assertEquals(owner, store.detail(1).getString("source_owner"))
            assertEquals(5, store.detail(1).getInt("level"))
            assertTrue(runCatching { store.importFrom(lines.joinToString("\n").reader().buffered(), owner) }.isFailure)
            assertEquals(1, store.page(null, "", 0).getJSONObject("page").getInt("total"))
        }
    }

    @Test fun storageFullPreservesExistingPermanentRecord() = withStore { name ->
        val limit = 262144L
        PhoneMemoryStore(context, name, budget = limit).use { store ->
            val protected = store.rememberExplicit(fixture, "fact", "permanent-test", true).getInt("id")
            var failure: Throwable? = null
            for (index in 1..30) {
                val fact = "I use " + "wood ".repeat(1500) + "for sample $index"
                failure = runCatching { store.rememberExplicit(fact, "fact", "budget-$index", false) }.exceptionOrNull()
                if (failure != null) break
            }
            assertTrue(failure is android.database.sqlite.SQLiteFullException)
            assertEquals(5, store.detail(protected).getInt("level"))
            assertTrue(store.page(null, "", 0).getJSONObject("storage").getLong("device_bytes") <= limit)
        }
    }

    private fun JSONObject.removePortable() = apply { remove("portable_backup") }
}
