package com.b7.companion

import android.content.ContentValues
import android.content.Context
import android.database.DatabaseErrorHandler
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteDatabaseCorruptException
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.io.BufferedReader
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.Writer
import java.security.KeyStore
import java.time.Instant
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.Mac
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import org.json.JSONArray
import org.json.JSONObject

internal class PhoneMemoryStore(
    context: Context,
    private val name: String = "b7-phone-memory-v1",
    private val clock: () -> Instant = { Instant.now() },
    private val budget: Long = PhoneMemoryPolicy.BUDGET,
) : AutoCloseable {
    private val maxLineBytes = 8 * 1024 * 1024
    private val chunkSize = 128 * 1024
    private val file = File(context.noBackupFilesDir, "$name.sqlite3")
    private val keystore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    private fun key(alias: String, algorithm: String, purposes: Int, configure: KeyGenParameterSpec.Builder.() -> Unit): SecretKey {
        val id = "$name-$alias"
        (keystore.getKey(id, null) as? SecretKey)?.let { return it }
        check(!file.exists()) { "Memory key unavailable. The original database has been preserved." }
        return KeyGenerator.getInstance(algorithm, "AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder(id, purposes).setKeySize(256).apply(configure).build())
            generateKey()
        }
    }

    private val encryption = key("aes", KeyProperties.KEY_ALGORITHM_AES,
        KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT) {
        setBlockModes(KeyProperties.BLOCK_MODE_GCM)
        setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
    }
    private val indexing = key("hmac", KeyProperties.KEY_ALGORITHM_HMAC_SHA256, KeyProperties.PURPOSE_SIGN) {}
    private val db = SQLiteDatabase.openDatabase(file.path, null,
        SQLiteDatabase.OPEN_READWRITE or SQLiteDatabase.CREATE_IF_NECESSARY or SQLiteDatabase.NO_LOCALIZED_COLLATORS,
        DatabaseErrorHandler { throw SQLiteDatabaseCorruptException("Cannot open encrypted memory.") })

    init {
        require(budget in 262144L..PhoneMemoryPolicy.BUDGET)
        db.disableWriteAheadLogging()
        db.rawQuery("PRAGMA journal_mode=DELETE", null).use { check(it.moveToFirst() && it.getString(0) == "delete") }
        db.rawQuery("PRAGMA secure_delete=ON", null).use { it.moveToFirst() }
        db.setForeignKeyConstraintsEnabled(true)
        // Allow a second copy of the pages plus rollback-journal overhead.
        val maximum = budget * 49 / 100
        check(db.setMaximumSize(maximum) <= maximum + db.pageSize)
        check(db.version in 0..1)
        transaction {
            db.execSQL("CREATE TABLE IF NOT EXISTS records (id INTEGER PRIMARY KEY AUTOINCREMENT, level INTEGER NOT NULL, expiry INTEGER)")
            db.execSQL("CREATE TABLE IF NOT EXISTS payloads (id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE, part INTEGER NOT NULL, data BLOB NOT NULL, PRIMARY KEY(id,part)) WITHOUT ROWID")
            db.execSQL("CREATE INDEX IF NOT EXISTS by_level ON records(level,id)")
            db.execSQL("CREATE INDEX IF NOT EXISTS by_expiry ON records(expiry)")
            db.execSQL("CREATE TABLE IF NOT EXISTS terms(term TEXT NOT NULL, id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE, PRIMARY KEY(term,id)) WITHOUT ROWID")
            db.execSQL("CREATE INDEX IF NOT EXISTS terms_by_record ON terms(id)")
            db.execSQL("CREATE TABLE IF NOT EXISTS optouts (term TEXT PRIMARY KEY) WITHOUT ROWID")
            db.execSQL("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value INTEGER NOT NULL) WITHOUT ROWID")
            db.version = 1
        }
    }

    @Synchronized private fun <T> transaction(action: () -> T): T {
        db.beginTransaction()
        try {
            val result = action()
            db.setTransactionSuccessful()
            return result
        } finally { db.endTransaction() }
    }

    private fun hash(value: String): String = Mac.getInstance("HmacSHA256").run {
        init(indexing)
        Base64.getUrlEncoder().withoutPadding().encodeToString(doFinal(value.toByteArray()).copyOf(16))
    }

    private fun encrypt(id: Int, value: JSONObject): ByteArray = Cipher.getInstance("AES/GCM/NoPadding").run {
        init(Cipher.ENCRYPT_MODE, encryption)
        updateAAD("b7-memory-v1:$id".toByteArray())
        check(iv.size == 12)
        iv + doFinal(value.toString().toByteArray(Charsets.UTF_8))
    }

    private fun decrypt(id: Int, blob: ByteArray): JSONObject = Cipher.getInstance("AES/GCM/NoPadding").run {
        require(blob.size >= 28)
        init(Cipher.DECRYPT_MODE, encryption, GCMParameterSpec(128, blob, 0, 12))
        updateAAD("b7-memory-v1:$id".toByteArray())
        JSONObject(String(doFinal(blob, 12, blob.size - 12), Charsets.UTF_8))
    }

    private fun number(sql: String, vararg args: String): Long = db.rawQuery(sql, arrayOf(*args)).use {
        check(it.moveToFirst()); it.getLong(0)
    }
    private fun metadata(key: String) = number("SELECT COALESCE((SELECT value FROM metadata WHERE key=?),0)", key)
    private fun lastId() = number("SELECT COALESCE((SELECT seq FROM sqlite_sequence WHERE name='records'),0)")
    private fun put(key: String, value: Long) =
        db.execSQL("INSERT OR REPLACE INTO metadata(key,value) VALUES(?,?)", arrayOf(key, value))
    @Synchronized fun epoch() = metadata("epoch")
    private fun changed() = put("epoch", epoch() + 1)
    private fun active() = "(expiry IS NULL OR expiry > " + clock().toEpochMilli() + ")"

    private fun read(id: Int): JSONObject {
        val blob = ByteArrayOutputStream()
        db.rawQuery("SELECT data FROM payloads WHERE id=? ORDER BY part", arrayOf(id.toString())).use {
            while (it.moveToNext()) {
                val chunk = it.getBlob(0)
                check(blob.size() + chunk.size <= maxLineBytes)
                blob.write(chunk)
            }
        }
        return decrypt(id, blob.toByteArray())
    }

    @Synchronized fun detail(id: Int): JSONObject {
        if (number("SELECT count(*) FROM records WHERE id=? AND " + active(), id.toString()) == 0L)
            throw ChatException("Memory not found or expired.")
        return read(id)
    }

    private fun each(where: String = "1", pagination: String = "", use: (JSONObject) -> Unit) {
        db.rawQuery("SELECT id FROM records WHERE $where ORDER BY id DESC$pagination", null).use {
            while (it.moveToNext()) use(read(it.getInt(0)))
        }
    }
    private fun aliases(record: JSONObject) = record.optJSONArray("aliases")?.let {
        (0 until it.length()).map(it::getString)
    }.orEmpty()
    private fun factKeys(text: String, category: String) = buildSet {
        add("exact:" + PhoneMemoryPolicy.normalize(text))
        PhoneMemoryPolicy.identity(text, category)?.let { add("identity:" + it.first) }
    }
    private fun insertRow(id: Int? = null) = Math.toIntExact(db.insertOrThrow("records", null, ContentValues().apply {
        if (id != null) put("id", id)
        put("level", 1)
    }))

    private fun write(record: JSONObject) {
        val id = record.getInt("id")
        val text = record.getString("text")
        val category = record.getString("category")
        val values = ContentValues().apply {
            put("level", record.getInt("level"))
            if (record.isNull("expires_at")) putNull("expiry")
            else put("expiry", Instant.parse(record.getString("expires_at")).toEpochMilli())
        }
        val payload = encrypt(id, record)
        check(payload.size <= maxLineBytes) { "A memory contains too much evidence to save safely." }
        check(db.update("records", values, "id=?", arrayOf(id.toString())) == 1)
        db.delete("payloads", "id=?", arrayOf(id.toString()))
        db.compileStatement("INSERT INTO payloads(id,part,data) VALUES(?,?,?)").use { statement ->
            for ((part, offset) in payload.indices.step(chunkSize).withIndex()) {
                statement.bindLong(1, id.toLong()); statement.bindLong(2, part.toLong())
                statement.bindBlob(3, payload.copyOfRange(offset, minOf(payload.size, offset + chunkSize)))
                statement.executeInsert()
            }
        }
        db.delete("terms", "id=?", arrayOf(id.toString()))
        val terms = factKeys(text, category) + "#$category" + PhoneMemoryPolicy.keys(text).map { "word:$it" } +
            aliases(record).take(256).flatMap { factKeys(it, category) }
        db.compileStatement("INSERT OR IGNORE INTO terms(term,id) VALUES(?,?)").use { statement ->
            terms.forEach {
                statement.bindString(1, hash(it)); statement.bindLong(2, id.toLong()); statement.executeInsert()
            }
        }
    }

    private fun candidates(terms: Set<String>, limit: Int): List<JSONObject> {
        if (terms.isEmpty()) return emptyList()
        val hashes = terms.map(::hash).toTypedArray()
        val marks = hashes.joinToString(",") { "?" }
        return db.rawQuery(
            "SELECT r.id FROM terms t JOIN records r ON t.id=r.id WHERE " +
                active() + " AND t.term IN ($marks) GROUP BY r.id ORDER BY count(*) DESC,r.id DESC LIMIT $limit", hashes
        ).use { rows -> buildList { while (rows.moveToNext()) add(read(rows.getInt(0))) } }
    }
    private fun recall(terms: Set<String>) = candidates(terms.map {
        if (it.startsWith("#")) it else "word:$it"
    }.toSet(), 32)

    @Synchronized fun context(query: String, token: String): JSONArray = JSONArray(
        recall(PhoneMemoryPolicy.queryKeys(query)).asSequence().filter {
            val text = it.getString("text")
            it.getString("category") != "sensitive" && it.getString("activity") != "discontinued" &&
                PhoneMemoryPolicy.safeText(text) && token !in text && text.toByteArray(Charsets.UTF_8).size <= 500
        }.take(3).map {
            JSONObject().put("id", it.getInt("id")).put("revision", it.getInt("revision")).put("text", it.getString("text"))
                .put("category", it.getString("category")).put("level", it.getInt("level"))
        }.toList()
    )

    @Synchronized fun page(level: Int?, query: String, start: Int): JSONObject {
        require((level == null || level in 1..5) && start >= 0)
        val counts = JSONObject()
        (1..5).forEach { counts.put(it.toString(), number("SELECT count(*) FROM records WHERE level=? AND " + active(), it.toString())) }
        val items = JSONArray()
        val filter = active() + (level?.let { " AND level=$it" }.orEmpty())
        var matches = 0
        fun add(item: JSONObject) { item.remove("evidence"); items.put(item) }
        if (query.isBlank()) {
            matches = number("SELECT count(*) FROM records WHERE $filter").toInt()
            each(filter, " LIMIT 25 OFFSET $start") { add(it) }
        } else {
            val needle = PhoneMemoryPolicy.normalize(query)
            each(filter) {
                if (PhoneMemoryPolicy.normalize(it.getString("text")).contains(needle) || aliases(it).any { alias -> alias.contains(needle) }) {
                    if (matches in start until start + 25) add(it)
                    matches++
                }
            }
        }
        val used = file.length() + File(file.path + "-journal").length()
        return JSONObject().put("page", JSONObject().put("items", items).put("counts", counts)
            .put("total", matches).put("offset", start)).put("storage",
            JSONObject().put("device_bytes", used).put("shared_used_bytes", used).put("budget_bytes", budget))
    }

    private fun event(record: JSONObject, kind: String, now: Instant, context: String, text: String,
                      qualifies: Boolean = false, details: JSONObject = JSONObject()) {
        val evidence = record.getJSONArray("evidence")
        val lastId = (0 until evidence.length()).maxOfOrNull { evidence.getJSONObject(it).getLong("id") } ?: 0L
        evidence.put(JSONObject().put("id", lastId + 1).put("kind", kind).put("timestamp", now.toString())
            .put("context_id", context).put("text", text).put("qualifies", qualifies).put("details", details))
    }
    private fun expiry(record: JSONObject, now: Instant) =
        record.put("expires_at", PhoneMemoryPolicy.expiry(record.getInt("level"), now)?.toString() ?: JSONObject.NULL)
    private fun newRecord(text: String, category: String, now: Instant) =
        expiry(JSONObject().put("id", insertRow()).put("text", text).put("category", category).put("level", 1)
            .put("activity", "unknown").put("revision", 1).put("created_at", now.toString()).put("updated_at", now.toString())
            .put("last_seen_at", now.toString()).put("evidence", JSONArray()).put("aliases", JSONArray())
            .put("fact_key", JSONObject.NULL), now)

    private fun remember(text: String, category: String, conversation: String, now: Instant,
                         permanent: Boolean = false, automatic: Boolean = false): JSONObject {
        check(PhoneMemoryPolicy.safeText(text) && category in PhoneMemoryPolicy.categories - "sensitive")
        val keys = factKeys(text, category)
        val matches = candidates(keys, 3)
        check(matches.size <= 1) { "More than one memory matches. Edit the correct item in Memory." }
        val record = matches.singleOrNull() ?: newRecord(text, category, now)
        val previous = record.getInt("level")
        if (automatic) check(previous <= 3 && record.getString("category") == category) { "Protected or conflicting memory." }
        val identity = PhoneMemoryPolicy.identity(text, category)
        val old = PhoneMemoryPolicy.identity(record.getString("text"), record.getString("category"))
        check(identity == null || old == null || identity.first != old.first || identity.second == old.second) {
            "Conflicting memory. Use a correction or edit the record."
        }
        val evidence = record.getJSONArray("evidence")
        val prior = evidence.objects()
        val day = now.toString().take(10)
        val qualifies = prior.none { it.getString("context_id") == conversation ||
            it.optBoolean("qualifies") && it.getString("timestamp").startsWith(day) }
        if (permanent || prior.none { it.getString("context_id") == conversation && it.getString("timestamp").startsWith(day) })
            event(record, if (automatic) "mention" else "remember", now, conversation, text, qualifies,
                JSONObject().put("explicit", !automatic).put("permanent_confirmation", permanent))
        val normalized = PhoneMemoryPolicy.normalize(text)
        if (normalized != PhoneMemoryPolicy.normalize(record.getString("text")) && normalized !in aliases(record))
            record.getJSONArray("aliases").put(normalized)
        val next = if (permanent) 5 else PhoneMemoryPolicy.promoted(previous, record.getString("activity"), evidence)
        if (next != previous) {
            event(record, "promotion", now, conversation, text, details = JSONObject().put("from", previous).put("to", next))
            record.put("level", next).put("revision", record.getInt("revision") + 1)
        }
        if (!automatic) keys.forEach { db.delete("optouts", "term=?", arrayOf(hash(it))) }
        record.put("updated_at", now.toString()).put("last_seen_at", now.toString())
        write(expiry(record, now))
        return record
    }

    @Synchronized fun rememberExplicit(text: String, category: String, context: String, permanent: Boolean): JSONObject =
        transaction { expire(); remember(text, category, context, clock(), permanent) }

    private fun optOut(term: String) = db.execSQL("INSERT OR IGNORE INTO optouts(term) VALUES(?)", arrayOf(hash(term)))
    private fun suppress(record: JSONObject) {
        val category = record.getString("category")
        (aliases(record) + record.getString("text")).flatMap { factKeys(it, category) }.forEach(::optOut)
    }
    private fun correct(record: JSONObject, text: String, context: String, now: Instant, confirmSensitive: Boolean) {
        check(PhoneMemoryPolicy.safeText(text, confirmSensitive)) { "Confirm sensitive text. Credentials cannot be saved." }
        check(candidates(factKeys(text, record.getString("category")), 3).none { it.getInt("id") != record.getInt("id") }) {
            "The correction conflicts with another memory."
        }
        val previous = record.getString("text")
        (aliases(record) + previous).forEach { optOut("exact:" + PhoneMemoryPolicy.normalize(it)) }
        record.put("text", text).put("aliases", JSONArray()).put("fact_key", JSONObject.NULL)
        listOf("normalized", "identity", "value").forEach { record.remove(it) }
        event(record, "correction", now, context, text, details = JSONObject().put("previous_text", previous))
        record.put("revision", record.getInt("revision") + 1).put("updated_at", now.toString())
        write(record)
    }

    @Synchronized fun applyProposals(expectedEpoch: Long, before: JSONArray, proposals: JSONArray,
                                     message: String, context: String, token: String): Boolean {
        if (proposals.length() == 0) return false
        return transaction {
            if (blocked() || expectedEpoch != epoch()) return@transaction false
            require(proposals.length() in 1..4)
            val batch = proposals.objects()
            require(token !in message && batch.all { PhoneMemoryPolicy.validProposal(it, message) })
            expire()
            val seen = mutableSetOf<String>()
            val targets = mutableSetOf<Int>()
            val disclosed = before.objects().associateBy { it.getInt("id") }
            var corrected = false
            for (proposal in batch) {
                val fact = proposal.getString("fact")
                val category = proposal.getString("category")
                val keys = factKeys(fact, category)
                check(keys.none { it in seen || number("SELECT count(*) FROM optouts WHERE term=?", hash(it)) != 0L })
                seen.addAll(keys)
                if (proposal.getString("action") == "SAVE") {
                    remember(fact, category, context, clock(), automatic = true)
                } else {
                    val reference = proposal.getJSONObject("record")
                    val id = reference.getInt("id")
                    val old = detail(id)
                    val slot = PhoneMemoryPolicy.slot(fact)
                    check(targets.add(id) && disclosed[id]?.getInt("revision") == reference.getInt("revision") &&
                        old.getInt("revision") == reference.getInt("revision") && old.getInt("level") <= 3 &&
                        slot != null && slot == PhoneMemoryPolicy.slot(old.getString("text")) && old.getString("category") == category)
                    correct(old, fact, context, clock(), false)
                    corrected = true
                }
            }
            if (corrected) changed()
            corrected
        }
    }

    @Synchronized fun match(query: String): List<JSONObject> {
        val normalized = PhoneMemoryPolicy.normalize(query).trimEnd('!', '?')
        if (normalized in PhoneMemoryPolicy.references) return emptyList()
        return recall(PhoneMemoryPolicy.keys(query)).filter {
            PhoneMemoryPolicy.normalize(it.getString("text")).contains(normalized) || aliases(it).any { alias -> alias.contains(normalized) }
        }.take(2)
    }

    @Synchronized fun manage(path: String, method: String, body: JSONObject): JSONObject = transaction {
        if (path == "/memory/cleanup") return@transaction JSONObject().put("deleted", expire())
        if (path == "/memory/delete-levels") {
            val selected = body.getJSONArray("levels").let { array -> (0 until array.length()).map { array.getInt(it) }.toSet() }
            require(selected.isNotEmpty() && selected.all { it in 1..5 } && body.optBoolean("confirmed")
                && (5 !in selected || body.optBoolean("include_permanent")))
            val levels = selected.joinToString(",")
            put("auto_blocked", 1)
            val removed = deleteMatching("level IN ($levels)") { it.getInt("level") in selected }
            changed()
            return@transaction JSONObject().put("deleted", removed)
        }
        val record = detail(path.removePrefix("/memory/").toInt())
        check(record.getInt("revision") == body.getInt("revision")) { "Memory changed. Refresh before editing." }
        val level = record.getInt("level")
        if (method == "DELETE") {
            require(body.optBoolean("confirmed") && (level != 5 || body.optBoolean("include_permanent")))
            suppress(record)
            db.delete("records", "id=?", arrayOf(record.getInt("id").toString()))
            changed()
            return@transaction JSONObject().put("deleted", true)
        }
        check(method == "PUT")
        val now = clock()
        val text = record.getString("text")
        when {
            body.has("text") -> correct(record, body.getString("text"), "settings-edit", now, body.optBoolean("confirm_sensitive"))
            body.has("level") -> {
                val target = body.getInt("level")
                require(target in 1..5 && (level != 5 && target != 5 || body.optBoolean("confirm_permanent")))
                expiry(record.put("level", target), now)
                event(record, "level", now, "settings-level", text, details = JSONObject().put("from", level)
                    .put("to", target).put("permanent_confirmation", target == 5))
            }
            body.has("activity") -> {
                val activity = body.getString("activity")
                require(activity in PhoneMemoryPolicy.activities)
                record.put("activity", activity)
                event(record, "activity", now, "settings-activity", text)
            }
            body.has("positive_feedback") -> {
                val kind = if (body.getBoolean("positive_feedback")) "feedback_positive" else "feedback_negative"
                event(record, kind, now, "settings-feedback", text)
            }
            else -> throw ChatException("Choose a valid memory change.")
        }
        if (!body.has("text")) {
            record.put("revision", record.getInt("revision") + 1).put("updated_at", now.toString())
            write(record)
        }
        changed()
        record
    }

    private fun deleteMatching(selection: String, authorized: (JSONObject) -> Boolean): Int {
        val ids = db.rawQuery("SELECT id FROM records WHERE $selection", null).use {
            buildList { while (it.moveToNext()) add(it.getInt(0)) }
        }
        // Plaintext index metadata narrows candidates. Only authenticated payloads can authorize deletion.
        for (id in ids) {
            check(authorized(read(id))) { "Memory index disagrees with the authenticated record." }
            db.delete("records", "id=?", arrayOf(id.toString()))
        }
        return ids.size
    }

    private fun expire(): Int {
        val now = clock().toEpochMilli()
        return deleteMatching("level<4 AND expiry <= $now") {
            it.getInt("level") in 1..3 && !it.isNull("expires_at") &&
                Instant.parse(it.getString("expires_at")).toEpochMilli() <= now
        }
    }
    @Synchronized fun blocked() = metadata("auto_blocked") != 0L
    @Synchronized fun resumeAutomatic() = transaction { put("auto_blocked", 0); changed() }

    @Synchronized fun writeExport(output: Writer, backup: Boolean) {
        if (!backup) {
            output.write("{\"schema_version\":1,\"exported_at\":\"" + clock() + "\",\"memories\":[")
            var first = true
            each(active()) {
                if (!first) output.write(",")
                output.write(it.toString())
                first = false
            }
            output.write("]}")
            return
        }
        val header = JSONObject().put("schema_version", 1).put("portable_backup", true)
            .put("legacy_optouts", number("SELECT count(*) FROM optouts") > 0).put("legacy_auto_disabled", blocked())
            .put("last_id", lastId())
        output.write(header.toString() + "\n")
        var count = 0
        each { output.write(JSONObject().put("record", it).toString() + "\n"); count++ }
        output.write(JSONObject().put("complete", count).toString() + "\n")
    }

    private fun boundedLine(input: BufferedReader): String? {
        val line = StringBuilder()
        while (line.length < maxLineBytes) {
            when (val ch = input.read()) {
                -1 -> return line.takeIf { it.isNotEmpty() }?.toString()
                10 -> return line.toString()
                else -> line.append(ch.toChar())
            }
        }
        throw ChatException("A backup record is too large to import safely.")
    }

    @Synchronized fun importFrom(input: BufferedReader, expectedOwner: String?): Int = transaction {
        check(metadata("imported") == 0L && lastId() == 0L &&
            number("SELECT count(*) FROM optouts") == 0L) { "Import requires an unused memory store." }
        val header = JSONObject(boundedLine(input) ?: "")
        check(header.getInt("schema_version") == 1 &&
            (if (expectedOwner != null) header.getString("owner") == expectedOwner else header.optBoolean("portable_backup"))) {
            "Backup owner or format does not match."
        }
        var count = 0
        var maxId = 0
        while (true) {
            val line = JSONObject(boundedLine(input) ?: throw ChatException("Backup ended before it was complete."))
            if (line.has("complete")) {
                check(line.getInt("complete") == count && boundedLine(input) == null) { "Backup record count does not match." }
                break
            }
            val record = line.getJSONObject("record")
            val id = Math.toIntExact(record.getLong("id"))
            val level = record.getInt("level")
            require(id in 1 until Int.MAX_VALUE && level in 1..5 && record.getLong("revision") in 1L until Int.MAX_VALUE.toLong() &&
                record.getString("category") in PhoneMemoryPolicy.categories && record.getString("activity") in PhoneMemoryPolicy.activities &&
                PhoneMemoryPolicy.safeText(record.getString("text"), confirmSensitive = true) && record.isNull("expires_at") == (level >= 4))
            listOf("created_at", "updated_at", "last_seen_at").forEach { Instant.parse(record.getString(it)) }
            record.getJSONArray("evidence").objects().forEach {
                Instant.parse(it.getString("timestamp"))
                require(it.getLong("id") > 0 && it.getString("context_id").isNotBlank())
            }
            if (expectedOwner != null) record.put("source_owner", expectedOwner)
            insertRow(id)
            write(record)
            maxId = maxOf(maxId, id)
            count++
        }
        val sequence = maxOf(maxId, Math.toIntExact(header.optLong("last_id", 0)))
        require(sequence < Int.MAX_VALUE)
        if (sequence > maxId) {
            insertRow(sequence)
            db.delete("records", "id=?", arrayOf(sequence.toString()))
        }
        if (header.optBoolean("legacy_optouts") || header.optBoolean("legacy_auto_disabled")) put("auto_blocked", 1)
        put("imported", 1)
        changed()
        count
    }

    @Synchronized override fun close() = db.close()

    companion object {
        @Volatile private var instance: PhoneMemoryStore? = null
        @Synchronized fun onDevice(context: Context): PhoneMemoryStore =
            instance ?: PhoneMemoryStore(context.applicationContext).also { instance = it }
    }
}
