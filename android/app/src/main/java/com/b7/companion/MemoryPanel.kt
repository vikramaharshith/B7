package com.b7.companion

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.Alignment
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import android.content.SharedPreferences
import android.text.format.Formatter
import org.json.JSONObject

val MEMORY_LEVELS = listOf("Temporary · 24 hours", "Recurring · 7 days", "Established · 90 days",
    "Long-term · Indefinite", "Permanent · Explicit confirmation")

@Composable
fun MemoryPanel(state: ManagementState, address: String, prefs: SharedPreferences, changed: () -> Unit) {
    LaunchedEffect(state.items, state.diagnostics) {
        MemoryTrace.event("memory_composed", state.diagnostics, state.items.size)
    }
    val context = LocalContext.current
    val export = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/json")) { uri ->
        if (uri != null) state.export(address, context.contentResolver, uri)
    }
    val backup = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/x-ndjson")) { uri ->
        if (uri != null) state.export(address, context.contentResolver, uri, backup = true)
    }
    val restore = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) state.restore(address, context.contentResolver, uri, changed)
    }
    var dataAction by remember { mutableStateOf<String?>(null) }
    var manage by rememberSaveable(address) { mutableStateOf(false) }
    var selectedLevels by rememberSaveable(address) { mutableStateOf(intArrayOf()) }
    var deletion by remember(address) { mutableStateOf<Set<Int>?>(null) }

    val detail = state.detail
    if (detail != null) {
        MemoryDetail(state, detail, address, prefs, changed)
        return
    }

    LazyColumn(
        Modifier.fillMaxSize().testTag("memory_collections"),
        verticalArrangement = Arrangement.spacedBy(12.dp),
        contentPadding = PaddingValues(top = 12.dp, bottom = 20.dp),
    ) {
        item(key = "header") {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                ScreenTitle("Memory", "Browse what B7 has kept and manage how long it stays.")
                OutlinedTextField(
                    value = state.query, onValueChange = { state.query = it.take(200) },
                    label = { Text("Search saved memories") }, singleLine = true,
                    modifier = Modifier.fillMaxWidth(), shape = MaterialTheme.shapes.medium,
                    keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(imeAction = androidx.compose.ui.text.input.ImeAction.Search),
                    keyboardActions = androidx.compose.foundation.text.KeyboardActions(onSearch = { state.refresh(address, prefs) }),
                )
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically) {
                    TextButton(onClick = { manage = !manage }) {
                        Text(if (manage) "Hide actions" else "Storage & actions")
                    }
                    FilledTonalButton(onClick = { state.refresh(address, prefs) }, enabled = !state.busy) { Text("Search") }
                }
                Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilterChip(state.level == null, onClick = {
                        state.level = null; state.refresh(address, prefs)
                    }, enabled = !state.busy, label = { Text("All") }, modifier = Modifier.heightIn(min = 48.dp))
                    (1..5).forEach { level ->
                        val count = state.counts.optInt(level.toString(), -1).takeIf { it >= 0 }?.toString() ?: "?"
                        FilterChip(state.level == level, onClick = {
                            state.level = level; state.refresh(address, prefs)
                        }, enabled = !state.busy, label = { Text("L$level ($count)") },
                            modifier = Modifier.heightIn(min = 48.dp))
                    }
                }
                val level = state.level
                Text(if (level == null) "All levels" else MEMORY_LEVELS[level - 1],
                    style = MaterialTheme.typography.titleMedium)
                ManagementStatus(state)
            }
        }
        if (manage) item(key = "actions") {
            Panel {
                Text("Storage & actions", style = MaterialTheme.typography.titleMedium)
                val budget = state.storage.optLong("budget_bytes")
                val used = state.storage.optLong("shared_used_bytes")
                if (budget > 0) {
                    val usage = Formatter.formatShortFileSize(context, used)
                    val limit = Formatter.formatShortFileSize(context, budget)
                    Text("Phone memory usage: $usage of $limit")
                    LinearProgressIndicator(progress = { (used.toDouble() / budget).coerceIn(0.0, 1.0).toFloat() },
                        modifier = Modifier.fillMaxWidth())
                    Text("This device: ${Formatter.formatShortFileSize(context, state.storage.optLong("device_bytes"))}",
                        style = MaterialTheme.typography.bodySmall)
                } else {
                    Text("Refresh to load usage for the phone’s 1 GB budget.", style = MaterialTheme.typography.bodyMedium)
                }
                OutlinedButton(onClick = { state.refresh(address, prefs) }, enabled = !state.busy) { Text("Refresh") }
                OutlinedButton(onClick = { export.launch("b7-memories.json") }, enabled = !state.busy) { Text("Export JSON") }
                OutlinedButton(onClick = { dataAction = "backup" }, enabled = !state.busy) { Text("Create recovery file") }
                OutlinedButton(onClick = { dataAction = "restore" }, enabled = !state.busy) { Text("Restore recovery file") }
                OutlinedButton(onClick = { dataAction = "migrate" }, enabled = !state.busy) { Text("Import from current backend") }
                if (state.automaticPaused) {
                    Text("Automatic saving is paused to protect previous deletion or opt-out choices.")
                    TextButton(onClick = { dataAction = "resume" }, enabled = !state.busy) { Text("Resume automatic saving") }
                }
                OutlinedButton(onClick = {
                    state.mutate(address, prefs, "/memory/cleanup", "POST", JSONObject(), changed)
                }, enabled = !state.busy) { Text("Clean expired L1–L3") }
                HorizontalDivider()
                Text("Delete by level", style = MaterialTheme.typography.titleMedium)
                Column {
                    MEMORY_LEVELS.forEachIndexed { index, description ->
                        val level = index + 1
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            val label = "L$level · $description"
                            Checkbox(level in selectedLevels, onCheckedChange = { checked ->
                                selectedLevels = if (checked) selectedLevels + level else selectedLevels.filter { it != level }.toIntArray()
                            }, enabled = !state.busy, modifier = Modifier.semantics { contentDescription = label })
                            Text(label, style = MaterialTheme.typography.bodyMedium)
                        }
                    }
                }
                OutlinedButton(onClick = { deletion = selectedLevels.toSet() },
                    enabled = selectedLevels.isNotEmpty() && !state.busy) { Text("Delete selected levels") }
                TextButton(onClick = { deletion = (1..5).toSet() }, enabled = !state.busy,
                    colors = ButtonDefaults.textButtonColors(contentColor = MaterialTheme.colorScheme.error)) { Text("Clear all") }
            }
        }
        if (!state.busy && state.items.isEmpty() && state.counts.length() > 0) item(key = "empty") {
            Panel { Text("No matching memories", style = MaterialTheme.typography.titleMedium)
                Text("Try another level or clear the search.") }
        }
        items(state.items, key = { it.getInt("id") }) { memory ->
            OutlinedCard(onClick = { state.open(address, prefs, memory.getInt("id")) },
                enabled = !state.busy, modifier = Modifier.fillMaxWidth(),
                colors = CardDefaults.outlinedCardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow),
                shape = MaterialTheme.shapes.large) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("L${memory.getInt("level")} · ${memory.getString("category")} · ${memory.getString("activity")}",
                        style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.secondary)
                    Text(memory.getString("text"), style = MaterialTheme.typography.bodyLarge,
                        maxLines = 4, overflow = TextOverflow.Ellipsis)
                    Text("Updated ${memory.getString("updated_at").take(10)}", style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        }
        if (state.total > state.items.size || state.offset > 0) item(key = "pagination") {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("${state.offset + state.items.size} of ${state.total}", style = MaterialTheme.typography.labelMedium)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = { state.refresh(address, prefs, (state.offset - 25).coerceAtLeast(0)) },
                        enabled = state.offset > 0 && !state.busy, modifier = Modifier.weight(1f)) { Text("Previous") }
                    OutlinedButton(onClick = { state.refresh(address, prefs, state.offset + 25) },
                        enabled = state.offset + state.items.size < state.total && !state.busy,
                        modifier = Modifier.weight(1f)) { Text("Next") }
                }
            }
        }
    }

    dataAction?.let { action ->
        val message = when (action) {
            "backup" -> "The recovery file contains readable memories and their evidence. Save it to private storage and keep it encrypted."
            "restore" -> "Restore into an unused store. Continue only with your own trusted recovery file. It may contain permanent memories."
            "resume" -> "Old opt-out rules from backups and bulk deletions cannot be checked individually. Previously forgotten facts may be saved again if you mention them."
            else -> "Import records for this device from the configured backend. The phone store must be unused. The backend copy stays available for rollback."
        }
        AlertDialog(onDismissRequest = { dataAction = null }, title = { Text("Confirm memory action") },
            text = { Text(message) },
            confirmButton = { TextButton(onClick = {
                dataAction = null
                when (action) {
                    "backup" -> backup.launch("b7-memory-backup.ndjson")
                    "restore" -> restore.launch(arrayOf("application/x-ndjson", "application/octet-stream", "text/plain"))
                    "resume" -> state.resumeAutomatic(address)
                    else -> state.migrate(address, prefs, changed)
                }
            }) { Text("Continue") } },
            dismissButton = { TextButton(onClick = { dataAction = null }) { Text("Cancel") } })
    }

    deletion?.let { levels ->
        AlertDialog(
            onDismissRequest = { deletion = null },
            title = { Text("Delete ${levels.sorted().joinToString { "L$it" }} memories?") },
            text = { Text(if (5 in levels) "This permanently removes the selected memories, including L5, and their evidence."
                else "This permanently removes the selected memories and their evidence.") },
            confirmButton = { TextButton(onClick = {
                state.mutate(address, prefs, "/memory/delete-levels", "POST", MemoryActions.bulk(levels, true), changed)
                deletion = null; selectedLevels = intArrayOf()
            }, enabled = !state.busy) { Text(if (5 in levels) "Confirm including L5" else "Confirm deletion") } },
            dismissButton = { TextButton(onClick = { deletion = null }) { Text("Cancel") } },
        )
    }
}

@Composable
private fun MemoryDetail(state: ManagementState, memory: JSONObject, address: String, prefs: SharedPreferences, changed: () -> Unit) {
    val id = memory.getInt("id")
    val revision = memory.getInt("revision")
    val currentLevel = memory.getInt("level")
    var text by remember(id, revision) { mutableStateOf(memory.getString("text")) }
    var sensitive by remember(id, revision) { mutableStateOf(false) }
    var targetLevel by remember(id, revision) { mutableStateOf(currentLevel) }
    var confirmation by remember { mutableStateOf<String?>(null) }
    var historyLimit by remember(id) { mutableStateOf(25) }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton(onClick = { state.close() }, enabled = !state.busy) { Text("Back to collections") }
        Text("Memory #$id · L$currentLevel", style = MaterialTheme.typography.titleLarge)
        Text("${memory.getString("category")} · ${memory.getString("activity")} · revision $revision")
        listOf("created_at", "updated_at", "last_seen_at", "expires_at").forEach { key ->
            Text("${key.replace('_', ' ')}: ${if (memory.isNull(key)) "indefinite" else memory.optString(key)}", style = MaterialTheme.typography.bodySmall)
        }
        OutlinedTextField(text, { text = it.take(8000) }, label = { Text("Full memory text") }, modifier = Modifier.fillMaxWidth(), minLines = 3)
        ToggleSetting("Explicitly allow sensitive personal information for this edit", sensitive) { sensitive = it }
        Text("Credentials are always rejected. Changes preserve importance and keep an audit history.", style = MaterialTheme.typography.bodySmall)
        Text("Relevant saved facts may be sent to the cloud AI provider for replies.", style = MaterialTheme.typography.bodySmall)
        Button(onClick = { confirmation = "edit" }, enabled = text.isNotBlank() && !state.busy) { Text("Save text") }
        ChoiceRow("Importance level", targetLevel.toString(), (1..5).map { it.toString() }) { targetLevel = it.toInt() }
        Text(MEMORY_LEVELS[targetLevel - 1], style = MaterialTheme.typography.bodySmall)
        Button(onClick = { confirmation = "level" }, enabled = targetLevel != currentLevel && !state.busy) { Text("Change level") }
        ChoiceRow("Activity (independent of importance)", memory.getString("activity"), listOf("active", "paused", "discontinued", "unknown")) { value ->
            state.mutate(address, prefs, "/memory/$id", "PUT", JSONObject().put("revision", revision).put("activity", value), changed)
        }
        Text("Feedback informs future promotion when recurrence qualifies.", style = MaterialTheme.typography.bodySmall)
        Row(Modifier.horizontalScroll(rememberScrollState())) {
            TextButton(onClick = {
                state.mutate(address, prefs, "/memory/$id", "PUT",
                    JSONObject().put("revision", revision).put("positive_feedback", true), changed)
            }, enabled = !state.busy) { Text("Useful memory") }
            TextButton(onClick = {
                state.mutate(address, prefs, "/memory/$id", "PUT",
                    JSONObject().put("revision", revision).put("positive_feedback", false), changed)
            }, enabled = !state.busy) { Text("Not useful") }
        }
        OutlinedButton(onClick = { confirmation = "delete" }, enabled = !state.busy) { Text("Delete this memory") }
        ManagementStatus(state)
        Text("Promotion and change history", style = MaterialTheme.typography.titleMedium)
        val evidence = memory.getJSONArray("evidence")
        val changes = (0 until evidence.length()).map { evidence.getJSONObject(it) }.filter { it.getString("kind") != "mention" }
        Text("${evidence.length()} evidence events. Export includes the complete record.", style = MaterialTheme.typography.bodySmall)
        changes.takeLast(historyLimit).reversed().forEach { event ->
            val details = event.getJSONObject("details")
            Text("${event.getString("timestamp")} · ${event.getString("kind")}", style = MaterialTheme.typography.labelMedium)
            if (details.has("from") && details.has("to")) Text("${details.opt("from")} → ${details.opt("to")}")
            Text(details.optString("reason", if (event.getString("kind") == "promotion") "Cross-day/context evidence met the promotion policy." else "Recorded memory change."))
            if (details.has("previous_text")) Text("Previous text: ${details.getString("previous_text")}")
            HorizontalDivider()
        }
        if (changes.size > historyLimit) OutlinedButton(onClick = { historyLimit += 25 }) { Text("Show more history") }
    }
    confirmation?.let { action ->
        val description = when (action) {
            "edit" -> "Save this full replacement text? Importance remains L$currentLevel.\n\n$text"
            "level" -> "Change L$currentLevel to L$targetLevel (${MEMORY_LEVELS[targetLevel - 1]})?${if (currentLevel == 5 || targetLevel == 5) " This is an explicit change to permanent memory." else ""}"
            else -> "Delete this memory and its evidence?${if (currentLevel == 5) " This is permanent L5 memory." else ""} This cannot be undone."
        }
        AlertDialog(onDismissRequest = { confirmation = null }, title = { Text("Confirm memory change") },
            text = { Column(Modifier.heightIn(max = 320.dp).verticalScroll(rememberScrollState())) { Text(description) } },
            confirmButton = { TextButton(onClick = {
                val body = when (action) {
                    "edit" -> JSONObject().put("revision", revision).put("text", text).put("confirm_sensitive", sensitive)
                    "level" -> MemoryActions.level(revision, targetLevel, currentLevel == 5 || targetLevel == 5)
                    else -> MemoryActions.delete(revision, currentLevel == 5)
                }
                state.mutate(address, prefs, "/memory/$id", if (action == "delete") "DELETE" else "PUT", body, changed)
                confirmation = null
            }) { Text(if (action == "level" && targetLevel == 5) "Confirm permanent L5" else "Confirm") } },
            dismissButton = { TextButton(onClick = { confirmation = null }) { Text("Cancel") } })
    }
}
