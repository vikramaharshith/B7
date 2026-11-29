package com.b7.companion

import android.Manifest
import android.app.Activity
import android.content.SharedPreferences
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.view.WindowCompat
import androidx.lifecycle.ViewModelProvider

class MainActivity : ComponentActivity() {
    private lateinit var chat: ChatState
    private lateinit var dictation: AndroidDictation
    private lateinit var output: AndroidSpeechOutput
    private lateinit var replySpeech: ReplySpeech

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        chat = ViewModelProvider(this)[ChatState::class.java]
        chat.configureDevice(applicationContext.getSharedPreferences("b7_prefs", MODE_PRIVATE))
        val management = ViewModelProvider(this)[ManagementState::class.java]
        val context = applicationContext
        output = AndroidSpeechOutput(context)
        replySpeech = ReplySpeech(output::speak, output::stop)
        replySpeech.update(VoiceSettings.load(getSharedPreferences("b7_prefs", MODE_PRIVATE)))
        dictation = AndroidDictation(context, { chat.message }, { chat.message = it; chat.persistDraft() }, output::stop)
        val phoneMemory = { PhoneMemoryStore.onDevice(context) }
        chat.usePhoneMemory(phoneMemory)
        management.usePhoneMemory(phoneMemory)
        setContent { B7Screen(this, chat, management, dictation, output, replySpeech) }
    }

    override fun onResume() {
        super.onResume()
        dictation.setForeground(true)
        replySpeech.setForeground(true)
        chat.onCompletedAiReply = replySpeech::completed
    }

    override fun onPause() {
        chat.onCompletedAiReply = null
        dictation.setForeground(false)
        replySpeech.setForeground(false)
        super.onPause()
    }

    override fun onStop() {
        dictation.cancel()
        output.release()
        chat.persistDraft()
        super.onStop()
    }
}

internal val primaryDestinations = listOf(Destination.CHAT, Destination.MEMORY, Destination.SETTINGS)

@Composable
private fun B7Screen(activity: Activity, chat: ChatState, management: ManagementState,
                     dictation: AndroidDictation, output: AndroidSpeechOutput, replySpeech: ReplySpeech) {
    val prefs = remember(activity) { activity.getSharedPreferences("b7_prefs", 0) }
    var awake by remember { mutableStateOf(isAwake(activity)) }
    var destinationName by rememberSaveable { mutableStateOf(Destination.CHAT.name) }
    val destination = Destination.entries.firstOrNull { it.name == destinationName } ?: Destination.CHAT
    val primary = if (destination in primaryDestinations) destination else Destination.SETTINGS
    var address by remember { mutableStateOf(prefs.getString("backend_url", "http://192.168.1.10:8000").orEmpty()) }
    var settings by remember { mutableStateOf(AppSettings.load(prefs)) }
    var voice by remember { mutableStateOf(VoiceSettings.load(prefs)) }
    var retainDraft by remember { mutableStateOf(HistoryCache.retainsDrafts(prefs)) }
    val stateHolder = rememberSaveableStateHolder()
    val keyboardVisible = WindowInsets.ime.getBottom(LocalDensity.current) > 0
    val notificationRequest = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted && isAwake(activity)) setAwake(activity, true)
    }
    val microphoneRequest = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission(), dictation::permissionResult)

    fun updateVoice(value: VoiceSettings) {
        replySpeech.update(value)
        voice = value
        value.save(prefs)
    }

    SideEffect {
        dictation.setChatReady(destination == Destination.CHAT && awake && !chat.busy)
        replySpeech.setChatVisible(destination == Destination.CHAT && awake)
    }

    fun update(value: AppSettings) {
        settings = value
        value.save(prefs)
        chat.applyRetention(value)
        if (value.historyRetention !in listOf("24h", "7d")) retainDraft = false
    }

    fun wake(value: Boolean) {
        if (!value) {
            dictation.setChatReady(false)
            replySpeech.setChatVisible(false)
        }
        awake = value
        setAwake(activity, value)
        if (value && Build.VERSION.SDK_INT >= 33 &&
            activity.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) notificationRequest.launch(Manifest.permission.POST_NOTIFICATIONS)
    }

    fun navigate(item: Destination) {
        if (item != Destination.CHAT) {
            dictation.setChatReady(false)
            replySpeech.setChatVisible(false)
        }
        chat.persistDraft()
        destinationName = item.name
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
        if (destination == Destination.MEMORY && management.detail == null) management.refresh(address, prefs)
    }

    val settingsChild = primary == Destination.SETTINGS && destination != primary
    val memoryDetail = destination == Destination.MEMORY && management.detail != null
    BackHandler(enabled = !keyboardVisible && (settingsChild || memoryDetail)) {
        if (memoryDetail) management.close() else navigate(Destination.SETTINGS)
    }

    val systemDark = isSystemInDarkTheme()
    val dark = settings.darkMode == "dark" || (settings.darkMode == "system" && systemDark)
    SideEffect {
        with(WindowCompat.getInsetsController(activity.window, activity.window.decorView)) {
            isAppearanceLightStatusBars = !dark
            isAppearanceLightNavigationBars = !dark
        }
    }

    B7Theme(dark) {
        Scaffold(
            topBar = {
                B7Header(awake, ::wake,
                    back = when {
                        settingsChild -> ({ navigate(Destination.SETTINGS) })
                        memoryDetail -> ({ management.close() })
                        else -> null
                    },
                    backLabel = if (memoryDetail) "Collections" else "Settings")
            },
            bottomBar = {
                if (!keyboardVisible) {
                    NavigationBar(containerColor = MaterialTheme.colorScheme.surface) {
                        primaryDestinations.forEach { item ->
                            NavigationBarItem(
                                selected = primary == item,
                                onClick = { if (item != destination) navigate(item) },
                                icon = { TabGlyph(item) },
                                label = { Text(item.label) },
                                colors = NavigationBarItemDefaults.colors(
                                    indicatorColor = MaterialTheme.colorScheme.primaryContainer,
                                    selectedIconColor = MaterialTheme.colorScheme.onPrimaryContainer,
                                ),
                            )
                        }
                    }
                }
            },
        ) { padding ->
            Box(Modifier.fillMaxSize().padding(padding).consumeWindowInsets(padding).imePadding(),
                contentAlignment = Alignment.TopCenter) {
                Box(Modifier.widthIn(max = 680.dp).fillMaxSize().padding(horizontal = 18.dp)) {
                    stateHolder.SaveableStateProvider(destination.name) {
                        val sync = { management.sync(address, prefs, settings) }
                        when (destination) {
                            Destination.CHAT -> ChatPane(chat, awake, address, settings, dictation, output.notice,
                                voice.spokenReplies, { updateVoice(voice.copy(spokenReplies = it)) }) {
                                dictation.tap(voice.recognitionLanguage) { microphoneRequest.launch(Manifest.permission.RECORD_AUDIO) }
                            }
                            Destination.MEMORY -> MemoryPanel(management, address, prefs) { chat.clearHistory() }
                            Destination.PERSONALITY -> PersonalityPanel(settings, ::update, management, sync)
                            Destination.BEHAVIOR -> BehaviorPanel(settings, ::update, management, sync,
                                retainDraft = retainDraft, changeDraftRetention = { enabled ->
                                    retainDraft = enabled
                                    HistoryCache.setDraftRetention(prefs, enabled)
                                    chat.persistDraft()
                                }) { mode ->
                                HistoryCache.confirmExpandedRetention(prefs, mode)
                                update(settings.copy(historyRetention = mode))
                            }
                            Destination.VOICE_VISION -> VoiceVisionPanel(activity, voice, output, ::updateVoice)
                            Destination.SETTINGS -> GeneralPanel(settings, ::update, address, {
                                chat.persistDraft()
                                address = it
                                prefs.edit().putString("backend_url", it).apply()
                                chat.switchBackend(it)
                                management.bind(it)
                            }, management, sync, { management.loadSettings(address, prefs, ::update) }, ::navigate) { target, migrate ->
                                DeviceIdentity.prepareCloud(prefs, target, copyFrom = address.takeIf { migrate })
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun B7Header(awake: Boolean, setAwake: (Boolean) -> Unit, back: (() -> Unit)?, backLabel: String) {
    Surface(color = MaterialTheme.colorScheme.background) {
        Row(
            Modifier.fillMaxWidth().windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal))
                .padding(horizontal = 18.dp, vertical = 5.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (back == null) {
                Text("B7", style = MaterialTheme.typography.headlineSmall, maxLines = 1,
                    overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            } else {
                TextButton(onClick = back, modifier = Modifier.weight(1f, fill = false)) {
                    Text(backLabel, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                Spacer(Modifier.weight(1f))
            }
            Text(if (awake) "Awake" else "Asleep", style = MaterialTheme.typography.labelLarge, maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                color = if (awake) MaterialTheme.colorScheme.secondary else MaterialTheme.colorScheme.onSurfaceVariant)
            Switch(checked = awake, onCheckedChange = setAwake, modifier = Modifier.semantics {
                contentDescription = if (awake) "Awake. Allow foreground chat" else "Asleep. Allow foreground chat"
            })
        }
    }
}

@Composable
private fun TabGlyph(destination: Destination) {
    val color = LocalContentColor.current
    Canvas(Modifier.size(22.dp).clearAndSetSemantics {}) {
        val width = 1.65.dp.toPx()
        val stroke = Stroke(width)
        val x = size.width
        val y = size.height
        fun line(x1: Float, y1: Float, x2: Float, y2: Float) =
            drawLine(color, Offset(x * x1, y * y1), Offset(x * x2, y * y2), width, StrokeCap.Round)
        when (destination) {
            Destination.CHAT -> {
                drawRoundRect(color, Offset(x * .12f, y * .15f), Size(x * .76f, y * .56f),
                    androidx.compose.ui.geometry.CornerRadius(x * .14f), style = stroke)
                line(.29f, .71f, .26f, .89f)
                line(.26f, .89f, .47f, .71f)
                line(.34f, .43f, .66f, .43f)
            }
            Destination.MEMORY -> {
                line(.5f, .12f, .91f, .34f)
                line(.91f, .34f, .5f, .57f)
                line(.5f, .57f, .09f, .34f)
                line(.09f, .34f, .5f, .12f)
                line(.09f, .53f, .5f, .76f)
                line(.5f, .76f, .91f, .53f)
                line(.09f, .71f, .5f, .94f)
                line(.5f, .94f, .91f, .71f)
            }
            else -> {
                for ((position, knob) in listOf(.24f to .36f, .50f to .66f, .76f to .44f)) {
                    line(.11f, position, .89f, position)
                    drawCircle(color, width * 1.4f, Offset(x * knob, y * position))
                }
            }
        }
    }
}
