package com.b7.companion

import android.content.ContentResolver
import android.content.SharedPreferences
import android.net.Uri
import android.os.Handler
import android.os.Looper
import androidx.compose.runtime.*
import androidx.lifecycle.ViewModel
import java.util.concurrent.Executors
import org.json.JSONArray
import org.json.JSONObject

object MemoryActions {
    fun level(revision: Int, level: Int, confirmed: Boolean): JSONObject {
        require(revision > 0 && level in 1..5 && (level != 5 || confirmed))
        return JSONObject().put("revision", revision).put("level", level).put("confirm_permanent", confirmed)
    }
    fun delete(revision: Int, includePermanent: Boolean) = JSONObject().put("revision", revision)
        .put("confirmed", true).put("include_permanent", includePermanent)
    fun bulk(levels: Set<Int>, confirmed: Boolean): JSONObject {
        require(levels.isNotEmpty() && levels.all { it in 1..5 } && confirmed)
        return JSONObject().put("levels", JSONArray(levels.sorted())).put("confirmed", true).put("include_permanent", 5 in levels)
    }
}

class ManagementState : ViewModel() {
    var busy by mutableStateOf(false); private set
    var status by mutableStateOf(""); private set
    var error by mutableStateOf(""); private set
    var level by mutableStateOf<Int?>(1)
    var query by mutableStateOf("")
    var offset by mutableStateOf(0); private set
    var total by mutableStateOf(0); private set
    var items by mutableStateOf<List<JSONObject>>(emptyList()); private set
    var counts by mutableStateOf(JSONObject()); private set
    var diagnostics by mutableStateOf<JSONObject?>(null); private set
    var storage by mutableStateOf(JSONObject()); private set
    var detail by mutableStateOf<JSONObject?>(null); private set
    private val worker = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    @Volatile private var cleared = false
    private var backend = ""
    private var phoneStore: (() -> PhoneMemoryStore)? = null
    var automaticPaused by mutableStateOf(false); private set

    internal fun usePhoneMemory(source: () -> PhoneMemoryStore) {
        phoneStore = source
    }

    fun bind(address: String) {
        if (backend != address) {
            backend = address; items = emptyList(); counts = JSONObject(); storage = JSONObject(); detail = null; total = 0; offset = 0
            status = ""; error = ""
            diagnostics = null
        }
    }

    private fun launch(address: String, action: () -> JSONObject, done: (JSONObject) -> Unit = {}) {
        if (busy) return
        bind(address)
        busy = true; error = ""; status = ""
        worker.execute {
            val result = runCatching(action)
            main.post {
                if (!cleared) {
                    if (backend == address) result.onSuccess {
                        try { done(it) } catch (_: Exception) { error = "Invalid backend response. Check the backend address and refresh." }
                    }.onFailure {
                        error = when (it) {
                            is android.database.sqlite.SQLiteFullException -> "Local memory is full. Existing records were preserved."
                            is ChatException -> it.message.orEmpty()
                            else -> "Could not verify the result. Refresh Memory before retrying."
                        }
                    }
                    busy = false
                }
            }
        }
    }

    private fun local(): PhoneMemoryStore = checkNotNull(phoneStore) { "On-device memory is unavailable." }.invoke()

    private fun page(selected: Int?, search: String, start: Int): JSONObject =
        local().let { it.page(selected, search, start).put("automatic_paused", it.blocked()) }

    internal fun applyPage(result: JSONObject) {
        val p = result.getJSONObject("page")
        val array = p.getJSONArray("items")
        items = (0 until array.length()).map { array.getJSONObject(it) }
        total = p.getInt("total"); offset = p.getInt("offset"); counts = p.getJSONObject("counts"); storage = result.getJSONObject("storage")
        diagnostics = p.optJSONObject("diagnostics")
        automaticPaused = result.optBoolean("automatic_paused")
        MemoryTrace.event("management_received", diagnostics, items.size)
    }

    fun refresh(address: String, prefs: SharedPreferences, start: Int = 0) {
        val selected = level; val search = query
        launch(address, { page(selected, search, start) }) { applyPage(it); status = "Memory on this phone." }
    }

    fun open(address: String, prefs: SharedPreferences, id: Int) {
        launch(address, { local().detail(id) }) { detail = it }
    }
    fun close() { detail = null }

    fun mutate(address: String, prefs: SharedPreferences, path: String, method: String, body: JSONObject?, changed: () -> Unit) {
        val selected = level; val search = query
        launch(address, {
            val text = body?.optString("text").orEmpty()
            if (text.isNotEmpty() && DeviceIdentity.containsCapability(prefs, text))
                throw ChatException("Private device credentials cannot be saved.")
            val result = local().manage(path, method, body ?: JSONObject())
            page(selected, search, 0).put("result", result)
        }) {
            applyPage(it)
            val result = it.getJSONObject("result")
            detail = if (result.has("text")) result else null
            changed(); status = "Memory change completed."
        }
    }

    fun sync(address: String, prefs: SharedPreferences, settings: AppSettings) {
        launch(address, { settings.save(prefs); JSONObject() }) { status = "Settings saved on this phone." }
    }
    fun loadSettings(address: String, prefs: SharedPreferences, loaded: (AppSettings) -> Unit) {
        launch(address, { AppSettings.load(prefs).toJson() }) { loaded(AppSettings.fromJson(it)); status = "Settings loaded from this phone." }
    }

    fun export(address: String, resolver: ContentResolver, uri: Uri, backup: Boolean = false) {
        launch(address, {
            val stream = resolver.openOutputStream(uri, "wt") ?: throw ChatException("Could not open the selected document.")
            stream.bufferedWriter(Charsets.UTF_8).use { local().writeExport(it, backup) }
            JSONObject()
        }) {
            status = if (backup) "Recovery file saved. Keep it private." else "JSON exported to the selected document."
        }
    }

    fun migrate(address: String, prefs: SharedPreferences, changed: () -> Unit) {
        val selected = level
        launch(address, {
            val token = DeviceIdentity.getOrCreate(prefs, address)
            val count = ManagementApi.migrate(address, token, local())
            page(selected, "", 0).put("imported", count)
        }) { applyPage(it); changed(); status = "Imported " + it.getInt("imported") + " records. The backend copy was preserved." }
    }

    fun restore(address: String, resolver: ContentResolver, uri: Uri, changed: () -> Unit) {
        val selected = level
        launch(address, {
            val source = resolver.openInputStream(uri) ?: throw ChatException("Could not open the selected recovery file.")
            val count = source.bufferedReader(Charsets.UTF_8).use { local().importFrom(it, expectedOwner = null) }
            page(selected, "", 0).put("imported", count)
        }) { applyPage(it); changed(); status = "Restored " + it.getInt("imported") + " records." }
    }

    fun resumeAutomatic(address: String) {
        val selected = level
        launch(address, { local().resumeAutomatic(); page(selected, "", 0) }) {
            applyPage(it); status = "Automatic saving resumed."
        }
    }
    override fun onCleared() { cleared = true; worker.shutdownNow(); main.removeCallbacksAndMessages(null) }
}
