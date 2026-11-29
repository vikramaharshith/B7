package com.b7.companion

import android.app.Activity
import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import kotlin.math.roundToInt
import java.util.Locale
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
    }, valueRange = 0f..max.toFloat(), steps = max - 1,
        modifier = Modifier.semantics { contentDescription = label })
}

@Composable
fun ToggleSetting(label: String, checked: Boolean, enabled: Boolean = true, change: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f))
        Switch(checked = checked, enabled = enabled, onCheckedChange = change,
            modifier = Modifier.semantics { contentDescription = label })
    }
}

@Composable
fun ManagementStatus(state: ManagementState) {
    val error = state.error.isNotEmpty()
    val notice = if (error) state.error else if (state.busy) "Working…" else state.status
    if (notice.isNotEmpty()) {
        Text(notice, color = if (error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodyMedium, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
    }
}

@Composable
private fun SettingsPage(title: String, supporting: String? = null, content: @Composable ColumnScope.() -> Unit) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(top = 12.dp, bottom = 24.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)) {
        ScreenTitle(title, supporting)
        content()
    }
}

@Composable
fun PersonalityPanel(settings: AppSettings, update: (AppSettings) -> Unit, state: ManagementState, sync: () -> Unit) {
    SettingsPage("Personality", "Changes apply to your next message.") {
        val p = settings.personality
        Panel {
        NumberSetting("Humor", p.humor) { update(settings.copy(personality = p.copy(humor = it))) }
        NumberSetting("Sarcasm", p.sarcasm) { update(settings.copy(personality = p.copy(sarcasm = it))) }
        NumberSetting("Friendliness", p.friendliness) { update(settings.copy(personality = p.copy(friendliness = it))) }
        NumberSetting("Directness", p.directness) { update(settings.copy(personality = p.copy(directness = it))) }
        ChoiceRow("Response length", p.responseLength, PersonalityPreferences.RESPONSE_LENGTHS) { update(settings.copy(personality = p.copy(responseLength = it))) }
        if (settings.verbosity != "personality") Text("Behavior currently overrides response length: ${settings.verbosity}.")
        }
        Button(onClick = sync, enabled = !state.busy) { Text("Sync settings with backend") }
        ManagementStatus(state)
    }
}

@Composable
fun BehaviorPanel(settings: AppSettings, update: (AppSettings) -> Unit, state: ManagementState,
                  sync: () -> Unit, retainDraft: Boolean, changeDraftRetention: (Boolean) -> Unit,
                  confirmRetention: (String) -> Unit) {
    var start by rememberSaveable(settings.quietStart) { mutableStateOf(settings.quietStart) }
    var end by rememberSaveable(settings.quietEnd) { mutableStateOf(settings.quietEnd) }
    var timeError by remember { mutableStateOf("") }
    var persistentHistory by rememberSaveable { mutableStateOf<String?>(null) }
    SettingsPage("Chat behavior") {
        Panel {
        ToggleSetting("Natural conversation style", settings.naturalStyle) { update(settings.copy(naturalStyle = it)) }
        ChoiceRow("Follow-up questions", settings.followUps, listOf("never", "rare", "sometimes")) { update(settings.copy(followUps = it)) }
        ChoiceRow("Response verbosity", settings.verbosity, listOf("personality", "concise", "balanced", "detailed")) { update(settings.copy(verbosity = it)) }
        }
        Panel {
        Text("Conversation history", style = MaterialTheme.typography.titleMedium)
        ChoiceRow("Recent conversation retention", settings.historyRetention, listOf("off", "session", "24h", "7d")) {
            if (it in listOf("24h", "7d")) persistentHistory = it else update(settings.copy(historyRetention = it))
        }
        Text("Off sends no prior messages. Session keeps chat in RAM. For a device-only cache, select 24h or 7d. Saved memories are separate.", style = MaterialTheme.typography.bodySmall)
        if (settings.historyRetention in listOf("24h", "7d")) {
            ToggleSetting("Keep drafts on this device", retainDraft, change = changeDraftRetention)
            Text("Keeps unsent messages and failed drafts for the selected retention period. Drafts may contain personal information.", style = MaterialTheme.typography.bodySmall)
        }
        }
        Panel {
        Text("Proactive preferences", style = MaterialTheme.typography.titleMedium)
        Text("Scheduling is not implemented. These are saved preferences only; no check-ins or notifications will be sent.")
        ToggleSetting("Enable when scheduling becomes available", settings.proactiveEnabled) { update(settings.copy(proactiveEnabled = it)) }
        NumberSetting("Teasing intensity", settings.teasing) { update(settings.copy(teasing = it)) }
        ChoiceRow("Check-in frequency", settings.checkIn, listOf("daily", "weekly", "monthly")) { update(settings.copy(checkIn = it)) }
        OutlinedTextField(start, { start = it }, label = { Text("Quiet hours start (HH:mm)") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(end, { end = it }, label = { Text("Quiet hours end (HH:mm)") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedButton(onClick = {
            try { update(settings.copy(quietStart = start, quietEnd = end)); timeError = "" }
            catch (ex: IllegalArgumentException) { timeError = ex.message.orEmpty() }
        }) { Text("Save quiet hours") }
        if (timeError.isNotEmpty()) Text(timeError, color = MaterialTheme.colorScheme.error)
        NumberSetting("Maximum notifications per day", settings.dailyLimit, 10) { update(settings.copy(dailyLimit = it)) }
        }
        Button(onClick = sync, enabled = !state.busy) { Text("Sync settings with backend") }
        ManagementStatus(state)
    }
    persistentHistory?.let { mode -> AlertDialog(onDismissRequest = { persistentHistory = null },
        title = { Text("Keep recent chat turns for $mode?") },
        text = { Text("Keep up to 200 recent messages or 256 KiB on this device. Chat can contain personal information. Expired messages are removed when the app reads or updates history.") },
        confirmButton = { TextButton(onClick = { confirmRetention(mode); persistentHistory = null }) { Text("Enable $mode retention") } },
        dismissButton = { TextButton(onClick = { persistentHistory = null }) { Text("Cancel") } }) }
}

@Composable
internal fun VoiceVisionPanel(activity: Activity, voice: VoiceSettings, output: AndroidSpeechOutput,
                             updateVoice: (VoiceSettings) -> Unit) {
    var chooser by remember { mutableStateOf("") }
    val lifecycle = (activity as LifecycleOwner).lifecycle
    DisposableEffect(lifecycle, output) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) output.prepare()
        }
        lifecycle.addObserver(observer)
        onDispose { lifecycle.removeObserver(observer) }
    }
    SettingsPage("Privacy and permissions") {
        Panel {
            val notifications = Build.VERSION.SDK_INT < 33 || permissionGranted(activity, Manifest.permission.POST_NOTIFICATIONS)
            Text("Notifications", style = MaterialTheme.typography.titleMedium)
            Text(if (notifications) "Allowed by Android." else "Turned off in Android.")
            Text("Awake allows chat while B7 is open. The optional notification opens B7 or switches it to Sleep.",
                style = MaterialTheme.typography.bodyMedium)
            OutlinedButton(onClick = { activity.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                Uri.parse("package:${activity.packageName}"))) }) { Text("Open Android app settings") }
        }
        Panel {
        Text("Voice", style = MaterialTheme.typography.titleMedium)
        ToggleSetting("Spoken replies", voice.spokenReplies) { updateVoice(voice.copy(spokenReplies = it)) }
        OutlinedButton(onClick = { chooser = "voice" }) {
            Text(if (voice.voiceId.isEmpty()) "Voice · Android default" else "Voice · " + voice.voiceId, maxLines = 2)
        }
        Text("Speaking speed · " + voice.speed + "×")
        Slider(value = voice.speed, onValueChange = { updateVoice(voice.copy(speed = it)) },
            valueRange = 0.5f..2f, steps = 5, modifier = Modifier.semantics { contentDescription = "Speaking speed" })
        val selectedLanguage = if (voice.recognitionLanguage.isEmpty()) "System default"
            else Locale.forLanguageTag(voice.recognitionLanguage).getDisplayName()
        OutlinedButton(onClick = { chooser = "language" }) { Text("Dictation language · " + selectedLanguage) }
        val mic = permissionGranted(activity, Manifest.permission.RECORD_AUDIO)
        Text(if (mic) "Microphone permission is granted." else "B7 asks for microphone permission when you tap Dictation.")
        Text("Dictation prefers on-device recognition. Your Android speech provider may use the internet when on-device recognition is unavailable.",
            style = MaterialTheme.typography.bodySmall)
        if (output.notice.isNotEmpty()) Text(output.notice, style = MaterialTheme.typography.bodySmall)
        }
    }
    if (chooser.isNotEmpty()) {
        val choosingVoice = chooser == "voice"
        val options = if (choosingVoice) listOf("" to "Android default") +
            output.voices.map { it.name to (it.locale.getDisplayName() + " · " + it.name) }
        else remember {
            listOf("" to "System default") + Locale.getISOLanguages()
                .map { it to Locale.forLanguageTag(it).getDisplayName() }.sortedBy { it.second }
        }
        AlertDialog(onDismissRequest = { chooser = "" },
            title = { Text(if (choosingVoice) "Installed offline voices" else "Dictation language") },
            text = {
                LazyColumn(Modifier.heightIn(max = 360.dp)) {
                    items(options) { (id, label) ->
                        TextButton(onClick = {
                            updateVoice(if (choosingVoice) voice.copy(voiceId = id) else voice.copy(recognitionLanguage = id))
                            chooser = ""
                        }, modifier = Modifier.fillMaxWidth()) { Text(label) }
                    }
                }
            },
            confirmButton = { TextButton(onClick = { chooser = "" }) { Text("Done") } })
    }
}

@Composable
private fun SettingsLink(label: String, supporting: String, open: () -> Unit) {
    Surface(onClick = open, modifier = Modifier.fillMaxWidth(), shape = MaterialTheme.shapes.medium,
        color = MaterialTheme.colorScheme.surfaceContainerLow,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant)) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(label, style = MaterialTheme.typography.titleMedium)
            Text(supporting, color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium)
        }
    }
}

@Composable
fun GeneralPanel(settings: AppSettings, update: (AppSettings) -> Unit,
                 address: String, saveAddress: (String) -> Unit,
                 state: ManagementState, sync: () -> Unit, load: () -> Unit, navigate: (Destination) -> Unit,
                 prepareCloud: (String, Boolean) -> String) {
    var draft by rememberSaveable(address) { mutableStateOf(address) }
    var connectionError by remember { mutableStateOf("") }
    var fingerprint by remember(draft) { mutableStateOf("") }
    var migrationTarget by remember { mutableStateOf<String?>(null) }
    fun enroll(target: String, migrate: Boolean) {
        try {
            fingerprint = prepareCloud(target, migrate)
            connectionError = ""
        } catch (ex: IllegalArgumentException) {
            connectionError = ex.message.orEmpty()
        } catch (ex: ChatException) {
            connectionError = ex.message.orEmpty()
        }
    }
    migrationTarget?.let { target ->
        AlertDialog(onDismissRequest = { migrationTarget = null },
            title = { Text("Carry over device identity?") },
            text = { Text("Only continue if you control $target. This lets that backend access the same device namespace after you migrate its SQLite data.") },
            confirmButton = { TextButton(onClick = {
                migrationTarget = null
                enroll(target, true)
            }) { Text("Carry over identity") } },
            dismissButton = { TextButton(onClick = { migrationTarget = null }) { Text("Cancel") } })
    }
    SettingsPage("Settings") {
        SettingsLink("Personality", "Tone, humor, and response length") { navigate(Destination.PERSONALITY) }
        SettingsLink("Chat behavior", "Conversation history, drafts, and proactive preferences") { navigate(Destination.BEHAVIOR) }
        SettingsLink("Privacy and permissions", "Notifications and future voice preferences") { navigate(Destination.VOICE_VISION) }
        Panel {
        Text("Memory & autonomy", style = MaterialTheme.typography.titleMedium)
        Text("B7 can save useful non-sensitive facts automatically. Permanent memories require your confirmation.")
        Text("Saved memories use the phone’s 1 GB budget. Open Memory to review levels, export, or move your existing memories.")
        OutlinedButton(onClick = { navigate(Destination.MEMORY) }) { Text("Manage memory and storage") }
        }
        Panel {
        ChoiceRow("Appearance", settings.darkMode, listOf("system", "light", "dark")) { update(settings.copy(darkMode = it)) }
        }
        Panel {
        Text("Backend connection", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(draft, { draft = it }, label = { Text("Python backend URL") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        Button(onClick = {
            try { saveAddress(ChatApi.normalizeBaseUrl(draft)); connectionError = "Address saved." }
            catch (ex: IllegalArgumentException) { connectionError = ex.message.orEmpty() }
        }, enabled = !state.busy) { Text("Save backend address") }
        if (connectionError.isNotEmpty()) Text(connectionError)
        if (draft.trim().startsWith("https://")) {
            OutlinedButton(onClick = { enroll(draft, false) }, enabled = !state.busy) { Text("Prepare HTTPS enrollment") }
            if (draft.trim().trimEnd('/') != address) {
                OutlinedButton(onClick = { migrationTarget = draft.trim() }, enabled = !state.busy) {
                    Text("Use current memory identity")
                }
            }
            if (fingerprint.isNotEmpty()) {
                Text("Device fingerprint for backend enrollment", style = MaterialTheme.typography.labelLarge)
                SelectionContainer { Text(fingerprint) }
            }
        }
        Text("Production requires HTTPS. Debug builds can use trusted LAN HTTP with the backend development exception enabled.", style = MaterialTheme.typography.bodySmall)
        Text("Groq credentials stay on the backend. The app never asks for or stores a Groq key.", style = MaterialTheme.typography.bodySmall)
        Button(onClick = sync, enabled = !state.busy) { Text("Save settings on this phone") }
        OutlinedButton(onClick = load, enabled = !state.busy) { Text("Reload local settings") }
        Text("Preferences save locally and are used for your chat requests.", style = MaterialTheme.typography.bodySmall)
        ManagementStatus(state)
        }
    }
}
