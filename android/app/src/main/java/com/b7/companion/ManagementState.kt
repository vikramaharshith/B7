package com.b7.companion

import android.content.ContentResolver
import android.content.SharedPreferences
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.provider.DocumentsContract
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

    fun bind(address: String) {
        if (backend != address) {
            backend = address; items = emptyList(); counts = JSONObject(); storage = JSONObject(); detail = null; total = 0; offset = 0
            status = ""; error = ""
            diagnostics = null
        }
    }

    private fun launch(address: String, prefs: SharedPreferences, action: (String) -> JSONObject,
                       failed: (Throwable) -> Unit = {}, done: (JSONObject) -> Unit = {}) {
        if (busy) return
        bind(address)
        busy = true; error = ""; status = ""
        worker.execute {
            val result = runCatching {
                val token = DeviceIdentity.getOrCreate(prefs, address)
                ManagementApi.register(address, token)
                action(token)
            }
            result.exceptionOrNull()?.let { failed(it) }
            main.post {
                if (!cleared) {
                    if (backend == address) result.onSuccess {
                        try { done(it) } catch (_: Exception) { error = "Invalid backend response. Check the backend address and refresh." }
                    }.onFailure { error = it.message?.take(350) ?: "Request failed. Check the backend connection." }
                    busy = false
                }
            }
        }
    }

    private fun page(address: String, token: String, selected: Int?, search: String, start: Int): JSONObject {
        val body = JSONObject().put("query", search).put("offset", start).put("limit", 25)
        if (selected != null) body.put("level", selected)
        return JSONObject().put("page", ManagementApi.request(address, token, "/memory/search", "POST", body))
            .put("storage", ManagementApi.request(address, token, "/memory/storage"))
    }

    internal fun applyPage(result: JSONObject) {
        val p = result.getJSONObject("page")
        val array = p.getJSONArray("items")
        items = (0 until array.length()).map { array.getJSONObject(it) }
        total = p.getInt("total"); offset = p.getInt("offset"); counts = p.getJSONObject("counts"); storage = result.getJSONObject("storage")
        diagnostics = p.optJSONObject("diagnostics")
        MemoryTrace.event("management_received", diagnostics, items.size)
    }

    fun refresh(address: String, prefs: SharedPreferences, start: Int = 0) {
        val selected = level; val search = query
        launch(address, prefs, { page(address, it, selected, search, start) }) { applyPage(it); status = "Memory refreshed." }
    }

    fun open(address: String, prefs: SharedPreferences, id: Int) {
        launch(address, prefs, { ManagementApi.request(address, it, "/memory/$id") }) { detail = it }
    }
    fun close() { detail = null }

    fun mutate(address: String, prefs: SharedPreferences, path: String, method: String, body: JSONObject?, changed: () -> Unit) {
        val selected = level; val search = query
        launch(address, prefs, { token ->
            val result = ManagementApi.request(address, token, path, method, body)
            page(address, token, selected, search, 0).put("result", result)
        }) {
            applyPage(it)
            val result = it.getJSONObject("result")
            detail = if (result.has("text")) result else null
            changed(); status = "Memory change completed."
        }
    }

    fun sync(address: String, prefs: SharedPreferences, settings: AppSettings) {
        launch(address, prefs, { ManagementApi.request(address, it, "/settings", "PUT", settings.toJson()) }) { status = "Settings saved on device and backend." }
    }
    fun loadSettings(address: String, prefs: SharedPreferences, loaded: (AppSettings) -> Unit) {
        launch(address, prefs, { ManagementApi.request(address, it, "/settings") }) { loaded(AppSettings.fromJson(it)); status = "Backend settings loaded and saved on device." }
    }
    fun export(address: String, prefs: SharedPreferences, resolver: ContentResolver, uri: Uri) {
        launch(address, prefs, { token ->
            try {
                resolver.openOutputStream(uri, "wt")?.use { ManagementApi.export(address, token, it) }
                    ?: throw ChatException("Could not open the selected export document.")
            } catch (ex: Exception) {
                try { DocumentsContract.deleteDocument(resolver, uri) } catch (_: Exception) { }
                throw ex
            }
            JSONObject()
        }, failed = { try { DocumentsContract.deleteDocument(resolver, uri) } catch (_: Exception) { } }) { status = "JSON exported to the selected document." }
    }
    override fun onCleared() { cleared = true; worker.shutdownNow(); main.removeCallbacksAndMessages(null) }
}
