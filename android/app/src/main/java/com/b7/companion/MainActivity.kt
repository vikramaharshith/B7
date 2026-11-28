package com.b7.companion

import android.app.Activity
import android.content.SharedPreferences
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModelProvider

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        requestNotificationPermission(this)
        val chat = ViewModelProvider(this)[ChatState::class.java]
        chat.configureDevice(applicationContext.getSharedPreferences("b7_prefs", MODE_PRIVATE))
        val management = ViewModelProvider(this)[ManagementState::class.java]
        setContent { B7Screen(this, chat, management) }
    }
}

@Composable
private fun B7Screen(activity: Activity, chat: ChatState, management: ManagementState) {
    val prefs = remember { activity.getSharedPreferences("b7_prefs", 0) }
    var awake by remember { mutableStateOf(isAwake(activity)) }
    var destinationName by rememberSaveable { mutableStateOf(Destination.CHAT.name) }
    val destination = Destination.entries.firstOrNull { it.name == destinationName } ?: Destination.CHAT
    var address by remember { mutableStateOf(prefs.getString("backend_url", "http://192.168.1.10:8000").orEmpty()) }
    var settings by remember { mutableStateOf(AppSettings.load(prefs)) }
    fun update(value: AppSettings) { settings = value; value.save(prefs); chat.applyRetention(value) }
    fun wake(value: Boolean) {
        awake = value
        if (value) requestNotificationPermission(activity)
        setAwake(activity, value)
    }
    DisposableEffect(prefs) {
        val listener = SharedPreferences.OnSharedPreferenceChangeListener { _, key ->
            if (key == "awake") awake = isAwake(activity)
        }
        prefs.registerOnSharedPreferenceChangeListener(listener)
        onDispose { prefs.unregisterOnSharedPreferenceChangeListener(listener) }
    }
    LaunchedEffect(address, destination) {
        management.bind(address)
        if (destination == Destination.MEMORY) management.refresh(address, prefs)
    }
    val dark = when (settings.darkMode) { "dark" -> true; "light" -> false; else -> isSystemInDarkTheme() }
    val colors = if (dark) darkColorScheme(primary = Color(0xFFC8B6F2)) else lightColorScheme(primary = Color(0xFF6953A7), background = Color(0xFFF9F8FC), surface = Color.White)
    MaterialTheme(colorScheme = colors) {
        Scaffold { inset ->
            Column(Modifier.fillMaxSize().padding(inset).imePadding().padding(16.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("B7", style = MaterialTheme.typography.headlineMedium, modifier = Modifier.weight(1f))
                    Text(if (awake) "Awake" else "Asleep")
                    Spacer(Modifier.width(10.dp))
                    Switch(checked = awake, onCheckedChange = { wake(it) })
                }
                Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Destination.entries.forEach { item ->
                        FilterChip(selected = destination == item, onClick = { destinationName = item.name }, label = { Text(item.label) })
                    }
                }
                Spacer(Modifier.height(8.dp))
                Box(Modifier.weight(1f).fillMaxWidth()) {
                    val sync = { management.sync(address, prefs, settings) }
                    when (destination) {
                        Destination.CHAT -> ChatPane(chat, awake, address, settings)
                        Destination.MEMORY -> MemoryPanel(management, address, prefs) { chat.clearHistory() }
                        Destination.PERSONALITY -> PersonalityPanel(settings, { update(it) }, management, sync)
                        Destination.BEHAVIOR -> BehaviorPanel(settings, { update(it) }, management, sync) { mode ->
                            HistoryCache.confirmExpandedRetention(prefs, mode)
                            update(settings.copy(historyRetention = mode))
                        }
                        Destination.VOICE_VISION -> VoiceVisionPanel(activity, settings) { update(it) }
                        Destination.SETTINGS -> GeneralPanel(activity, settings, { update(it) }, address, {
                            address = it; prefs.edit().putString("backend_url", it).apply(); chat.switchBackend(it); management.bind(it)
                        }, awake, { wake(it) }, management, sync,
                            { management.loadSettings(address, prefs) { update(it) } },
                            { destinationName = Destination.MEMORY.name })
                    }
                }
            }
        }
    }
}

@Composable
private fun ChatPane(chat: ChatState, awake: Boolean, address: String, settings: AppSettings) {
    val listState = rememberLazyListState()
    LaunchedEffect(chat.lines.size, chat.busy) {
        if (chat.lines.isNotEmpty()) listState.animateScrollToItem(chat.lines.lastIndex)
    }
    Column(Modifier.fillMaxSize()) {
        Text("Text-first companion - Prototype", style = MaterialTheme.typography.bodySmall)
        if (chat.mode == "demo") Text("Demo mode - no AI key configured on backend", style = MaterialTheme.typography.bodySmall)
        LazyColumn(state = listState, modifier = Modifier.weight(1f).fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(10.dp), contentPadding = PaddingValues(vertical = 12.dp)) {
            items(chat.lines) { item ->
                Surface(color = if (item.speaker == "B7") MaterialTheme.colorScheme.secondaryContainer else MaterialTheme.colorScheme.surfaceVariant,
                    shape = RoundedCornerShape(14.dp), modifier = Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(14.dp)) {
                        Text(if (item.failed) "You - Not sent" else item.speaker, style = MaterialTheme.typography.labelMedium)
                        Spacer(Modifier.height(4.dp))
                        Text(item.text)
                    }
                }
            }
        }
        if (chat.busy) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                Text("B7 is replying...", style = MaterialTheme.typography.bodySmall)
            }
        }
        if (chat.error.isNotEmpty()) Text(chat.error, color = MaterialTheme.colorScheme.error)
        Row(verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(value = chat.message, onValueChange = { chat.message = it }, enabled = awake && !chat.busy,
                placeholder = { Text(if (awake) "Ask B7..." else "Wake B7 to chat") }, modifier = Modifier.weight(1f), maxLines = 3,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                keyboardActions = KeyboardActions(onSend = { chat.submit(address, awake, settings.personality, settings) }))
            Spacer(Modifier.width(8.dp))
            Button(onClick = { chat.submit(address, awake, settings.personality, settings) }, enabled = awake && !chat.busy && chat.message.isNotBlank()) { Text("Send") }
        }
    }
}
