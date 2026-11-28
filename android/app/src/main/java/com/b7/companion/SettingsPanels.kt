package com.b7.companion

import android.app.Activity
import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlin.math.roundToInt
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.LifecycleOwner

@Composable
private fun permissionGranted(activity: Activity, permission: String): Boolean {
    var granted by remember { mutableStateOf(activity.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED) }
    DisposableEffect(activity, permission) {
        val owner = activity as? LifecycleOwner
        val observer = LifecycleEventObserver { _, event -> if (event == Lifecycle.Event.ON_RESUME) granted = activity.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED }
        owner?.lifecycle?.addObserver(observer)
        onDispose { owner?.lifecycle?.removeObserver(observer) }
    }
    return granted
}

@Composable
fun ChoiceRow(label: String, current: String, options: List<String>, change: (String) -> Unit) {
    Text(label, style = MaterialTheme.typography.labelLarge)
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        options.forEach { value -> FilterChip(selected = current == value, onClick = { change(value) }, label = { Text(value.replaceFirstChar { it.uppercase() }) }) }
    }
}

@Composable
fun NumberSetting(label: String, value: Int, max: Int = 4, change: (Int) -> Unit) {
    Text("$label: $value", style = MaterialTheme.typography.labelLarge)
    Slider(value = value.toFloat(), onValueChange = {
        val next = it.roundToInt().coerceIn(0, max)
        if (next != value) change(next)
    }, valueRange = 0f..max.toFloat(), steps = max - 1)
}

@Composable
fun ToggleSetting(label: String, checked: Boolean, enabled: Boolean = true, change: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f))
        Switch(checked = checked, enabled = enabled, onCheckedChange = change)
    }
}

@Composable
fun ManagementStatus(state: ManagementState) {
    if (state.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
    if (state.error.isNotEmpty()) Text(state.error, color = MaterialTheme.colorScheme.error)
    if (state.status.isNotEmpty()) Text(state.status, style = MaterialTheme.typography.bodySmall)
}

@Composable
fun PersonalityPanel(settings: AppSettings, update: (AppSettings) -> Unit, state: ManagementState, sync: () -> Unit) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text("Personality", style = MaterialTheme.typography.titleLarge)
        Text("Changes save on this device and apply to your next chat message.")
        val p = settings.personality
        NumberSetting("Humor", p.humor) { update(settings.copy(personality = p.copy(humor = it))) }
        NumberSetting("Sarcasm", p.sarcasm) { update(settings.copy(personality = p.copy(sarcasm = it))) }
        NumberSetting("Friendliness", p.friendliness) { update(settings.copy(personality = p.copy(friendliness = it))) }
        NumberSetting("Directness", p.directness) { update(settings.copy(personality = p.copy(directness = it))) }
        ChoiceRow("Response length", p.responseLength, PersonalityPreferences.RESPONSE_LENGTHS) { update(settings.copy(personality = p.copy(responseLength = it))) }
        if (settings.verbosity != "personality") Text("Behavior currently overrides response length: ${settings.verbosity}.")
        OutlinedTextField(value = "", onValueChange = {}, enabled = false, label = { Text("Custom instructions — not supported") }, modifier = Modifier.fillMaxWidth())
        Button(onClick = sync, enabled = !state.busy) { Text("Sync settings with backend") }
        ManagementStatus(state)
    }
}

@Composable
fun BehaviorPanel(settings: AppSettings, update: (AppSettings) -> Unit, state: ManagementState, sync: () -> Unit) {
    var start by remember(settings.quietStart) { mutableStateOf(settings.quietStart) }
    var end by remember(settings.quietEnd) { mutableStateOf(settings.quietEnd) }
    var timeError by remember { mutableStateOf("") }
    var persistentHistory by remember { mutableStateOf<String?>(null) }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text("Chat behavior", style = MaterialTheme.typography.titleLarge)
        ToggleSetting("Natural conversation style", settings.naturalStyle) { update(settings.copy(naturalStyle = it)) }
        ChoiceRow("Follow-up questions", settings.followUps, listOf("never", "rare", "sometimes")) { update(settings.copy(followUps = it)) }
        ChoiceRow("Response verbosity", settings.verbosity, listOf("personality", "concise", "balanced", "detailed")) { update(settings.copy(verbosity = it)) }
        ChoiceRow("Recent conversation retention", settings.historyRetention, listOf("off", "session", "24h", "7d")) {
            if (it in listOf("24h", "7d")) persistentHistory = it else update(settings.copy(historyRetention = it))
        }
        Text("Off sends no prior turns. Session keeps up to eight turns in RAM. 24h/7d require opt-in for a small device-only cache. Backend guards reject recognized private patterns but cannot classify every sensitive detail. Saved memories are separate.", style = MaterialTheme.typography.bodySmall)
        HorizontalDivider()
        Text("Proactive preferences", style = MaterialTheme.typography.titleMedium)
        Text("Scheduling is not implemented. These are saved preferences only; no check-ins or notifications will be sent.")
        ToggleSetting("Enable when scheduling becomes available", settings.proactiveEnabled) { update(settings.copy(proactiveEnabled = it)) }
        NumberSetting("Teasing intensity", settings.teasing) { update(settings.copy(teasing = it)) }
        ChoiceRow("Check-in frequency", settings.checkIn, listOf("daily", "weekly", "monthly")) { update(settings.copy(checkIn = it)) }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(start, { start = it }, label = { Text("Quiet start HH:mm") }, singleLine = true, modifier = Modifier.weight(1f))
            OutlinedTextField(end, { end = it }, label = { Text("Quiet end HH:mm") }, singleLine = true, modifier = Modifier.weight(1f))
        }
        OutlinedButton(onClick = {
            try { update(settings.copy(quietStart = start, quietEnd = end)); timeError = "" }
            catch (ex: IllegalArgumentException) { timeError = ex.message.orEmpty() }
        }) { Text("Save quiet hours") }
        if (timeError.isNotEmpty()) Text(timeError, color = MaterialTheme.colorScheme.error)
        NumberSetting("Maximum notifications per day", settings.dailyLimit, 10) { update(settings.copy(dailyLimit = it)) }
        Button(enabled = false, onClick = {}) { Text("Start proactive scheduling — unavailable") }
        Button(onClick = sync, enabled = !state.busy) { Text("Sync settings with backend") }
        ManagementStatus(state)
    }
    persistentHistory?.let { mode -> AlertDialog(onDismissRequest = { persistentHistory = null },
        title = { Text("Keep recent chat turns for $mode?") },
        text = { Text("This opts in to storing up to eight recent turns on this device. Conversation content may be personal; privacy guards are not comprehensive. Expired cached turns are removed when the app next reads or updates history. Session mode avoids disk history.") },
        confirmButton = { TextButton(onClick = { update(settings.copy(historyRetention = mode)); persistentHistory = null }) { Text("Enable $mode retention") } },
        dismissButton = { TextButton(onClick = { persistentHistory = null }) { Text("Cancel") } }) }
}

@Composable
fun VoiceVisionPanel(activity: Activity, settings: AppSettings, update: (AppSettings) -> Unit) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("Voice & Vision", style = MaterialTheme.typography.titleLarge)
        Text("Voice, screen sharing and camera are not implemented. Saving a preference does not enable them or request permissions.")
        ChoiceRow("Future voice preference", settings.voiceName, listOf("default", "calm", "bright")) { update(settings.copy(voiceName = it)) }
        ChoiceRow("Future speaking speed", settings.voiceSpeed, listOf("slow", "normal", "fast")) { update(settings.copy(voiceSpeed = it)) }
        val mic = permissionGranted(activity, Manifest.permission.RECORD_AUDIO)
        Text("Microphone permission: ${if (mic) "granted by Android" else "not granted / not requested"}.")
        Button(enabled = false, onClick = {}) { Text("Voice session — unavailable") }
        Text("Screen sharing: inactive. Android requires fresh user consent for each session.")
        Button(enabled = false, onClick = {}) { Text("Share screen — unavailable") }
        Text("Camera: future integration. No camera permission is requested.")
        Button(enabled = false, onClick = {}) { Text("Camera — unavailable") }
    }
}

@Composable
fun GeneralPanel(activity: Activity, settings: AppSettings, update: (AppSettings) -> Unit,
                 address: String, saveAddress: (String) -> Unit, awake: Boolean, setAwakeState: (Boolean) -> Unit,
                 state: ManagementState, sync: () -> Unit, load: () -> Unit, openMemory: () -> Unit) {
    var draft by remember(address) { mutableStateOf(address) }
    var connectionError by remember { mutableStateOf("") }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("Settings", style = MaterialTheme.typography.titleLarge)
        ToggleSetting("Awake", awake) { setAwakeState(it) }
        ChoiceRow("Appearance", settings.darkMode, listOf("system", "light", "dark")) { update(settings.copy(darkMode = it)) }
        Text("Backend connection", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(draft, { draft = it }, label = { Text("Python backend URL") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        Button(onClick = {
            try { saveAddress(ChatApi.normalizeBaseUrl(draft)); connectionError = "Address saved." }
            catch (ex: IllegalArgumentException) { connectionError = ex.message.orEmpty() }
        }, enabled = !state.busy) { Text("Save backend address") }
        if (connectionError.isNotEmpty()) Text(connectionError)
        Text("Private management uses a random secret, not a public device ID. HTTPS is required. Trusted LAN HTTP testing needs backend B7_ALLOW_INSECURE_MEMORY_HTTP=1.", style = MaterialTheme.typography.bodySmall)
        Text("Groq credentials stay on the backend. The app never asks for or stores a Groq key.", style = MaterialTheme.typography.bodySmall)
        Button(onClick = sync, enabled = !state.busy) { Text("Save / sync all settings") }
        OutlinedButton(onClick = load, enabled = !state.busy) { Text("Load backend settings") }
        Text("Preferences save locally immediately; sync stores the profile on this device's backend namespace.", style = MaterialTheme.typography.bodySmall)
        HorizontalDivider()
        Text("Storage, export and deletion", style = MaterialTheme.typography.titleMedium)
        Text("Structured memory has a shared 1 GB backend budget. The Memory screen shows live usage, all five collections, JSON export and confirmed deletion.")
        if (state.storage.has("budget_bytes")) Text("Device: ${state.storage.optLong("device_bytes")} bytes. Shared: ${state.storage.optLong("shared_used_bytes")} / ${state.storage.optLong("budget_bytes")} bytes.")
        Button(onClick = openMemory) { Text("Manage memory and storage") }
        Text("Privacy and permissions", style = MaterialTheme.typography.titleMedium)
        val notifications = Build.VERSION.SDK_INT < 33 || permissionGranted(activity, Manifest.permission.POST_NOTIFICATIONS)
        Text("Notifications: ${if (notifications) "permitted by Android" else "not permitted"}. Awake is a status notification, not a continuous service.")
        OutlinedButton(onClick = { activity.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${activity.packageName}"))) }) { Text("Open Android app permissions") }
        Text("Automatic memory saves only narrow non-sensitive assertions. L5 requires explicit confirmation. No voice, screen capture, camera or proactive scheduling is running.", style = MaterialTheme.typography.bodySmall)
        ManagementStatus(state)
    }
}
