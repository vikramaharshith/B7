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
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import android.content.SharedPreferences
import org.json.JSONObject

val MEMORY_LEVELS = listOf("Temporary — 24 hours", "Recurring — 7 days", "Established — 90 days", "Long-term — indefinite, AI-managed", "Permanent — explicit confirmation")

@Composable
fun MemoryPanel(state: ManagementState, address: String, prefs: SharedPreferences, changed: () -> Unit) {
    LaunchedEffect(state.items, state.diagnostics) {
        MemoryTrace.event("memory_composed", state.diagnostics, state.items.size)
    }
    val context = LocalContext.current
    val export = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/json")) { uri ->
        if (uri != null) state.export(address, prefs, context.contentResolver, uri)
    }
    var selectedLevels by remember { mutableStateOf<Set<Int>>(emptySet()) }
    var deletion by remember { mutableStateOf<Set<Int>?>(null) }
    val detail = state.detail
    if (detail != null) {
        MemoryDetail(state, detail, address, prefs, changed)
        return
    }
    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text("Memory", style = MaterialTheme.typography.titleLarge)
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            FilterChip(state.level == null, onClick = { state.level = null; state.refresh(address, prefs) }, enabled = !state.busy, label = { Text("All") })
            (1..5).forEach { level ->
                FilterChip(state.level == level, onClick = { state.level = level; state.refresh(address, prefs) }, enabled = !state.busy,
                    label = { Text("L$level (${if (state.counts.has(level.toString())) state.counts.optInt(level.toString()).toString() else "?"})") })
            }
        }
        state.level?.let { Text("L$it: ${MEMORY_LEVELS[it - 1]}", style = MaterialTheme.typography.bodySmall) }
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            OutlinedTextField(state.query, { state.query = it.take(200) }, label = { Text("Search saved memories") }, singleLine = true, modifier = Modifier.weight(1f))
            Button(onClick = { state.refresh(address, prefs) }, enabled = !state.busy) { Text("Search") }
        }
        if (state.storage.has("budget_bytes")) Text("Device: ${state.storage.optLong("device_bytes")} bytes · shared backend: ${state.storage.optLong("shared_used_bytes")} / ${state.storage.optLong("budget_bytes")} bytes", style = MaterialTheme.typography.bodySmall)
        else Text("Storage usage is not loaded. Connect and refresh to view the shared 1 GB budget.", style = MaterialTheme.typography.bodySmall)
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            OutlinedButton(onClick = { state.refresh(address, prefs) }, enabled = !state.busy) { Text("Refresh") }
            OutlinedButton(onClick = { export.launch("b7-memories.json") }, enabled = !state.busy) { Text("Export JSON") }
            OutlinedButton(onClick = { state.mutate(address, prefs, "/memory/cleanup", "POST", JSONObject(), changed) }, enabled = !state.busy) { Text("Clean expired L1–L3") }
        }
        Text("Select levels to delete", style = MaterialTheme.typography.labelMedium)
        Row(Modifier.horizontalScroll(rememberScrollState())) {
            (1..5).forEach { level ->
                Row {
                    Checkbox(level in selectedLevels, onCheckedChange = { selectedLevels = if (it) selectedLevels + level else selectedLevels - level }, enabled = !state.busy)
                    Text("L$level", modifier = Modifier.padding(top = 12.dp))
                }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = { deletion = selectedLevels }, enabled = selectedLevels.isNotEmpty() && !state.busy) { Text("Delete selected levels") }
            OutlinedButton(onClick = { deletion = (1..5).toSet() }, enabled = !state.busy) { Text("Clear all") }
        }
        ManagementStatus(state)
        if (!state.busy && state.items.isEmpty() && state.counts.length() > 0) Text("No matching live memories. Save a fact in chat or change the collection/search.")
        LazyColumn(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            items(state.items, key = { it.getInt("id") }) { memory ->
                OutlinedCard(onClick = { if (!state.busy) state.open(address, prefs, memory.getInt("id")) }, modifier = Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(12.dp)) {
                        Text("L${memory.getInt("level")} · ${memory.getString("category")} · ${memory.getString("activity")}", style = MaterialTheme.typography.labelMedium)
                        Text(memory.getString("text").take(200))
                        Text("Updated ${memory.getString("updated_at")}", style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = { state.refresh(address, prefs, (state.offset - 25).coerceAtLeast(0)) }, enabled = state.offset > 0 && !state.busy) { Text("Previous") }
            Text("${state.offset + state.items.size} / ${state.total}", Modifier.padding(top = 12.dp))
            OutlinedButton(onClick = { state.refresh(address, prefs, state.offset + 25) }, enabled = state.offset + state.items.size < state.total && !state.busy) { Text("Next") }
        }
    }
    deletion?.let { levels ->
        AlertDialog(onDismissRequest = { deletion = null }, title = { Text("Delete ${levels.sorted().joinToString { "L$it" }} memories?") },
            text = { Text("This removes memories and their evidence.${if (5 in levels) " Permanent L5 memories ARE INCLUDED and will be deleted." else " Permanent L5 memories are not included."} This cannot be undone.") },
            confirmButton = { TextButton(onClick = {
                state.mutate(address, prefs, "/memory/delete-levels", "POST", MemoryActions.bulk(levels, true), changed)
                deletion = null; selectedLevels = emptySet()
            }) { Text(if (5 in levels) "Confirm including L5" else "Confirm deletion") } },
            dismissButton = { TextButton(onClick = { deletion = null }) { Text("Cancel") } })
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
