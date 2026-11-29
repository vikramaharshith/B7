package com.b7.companion

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.scale
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch

@Composable
internal fun ChatPane(chat: ChatState, awake: Boolean, address: String, settings: AppSettings,
                      dictation: AndroidDictation, speechNotice: String, spokenReplies: Boolean,
                      toggleSpeech: (Boolean) -> Unit, tapMic: () -> Unit) {
    val listState = rememberLazyListState()
    val composerScroll = rememberScrollState()
    val scrollScope = rememberCoroutineScope()
    val canSend = awake && !chat.busy && dictation.phase == DictationPhase.IDLE && chat.message.isNotBlank()
    val awayFromLatest by remember { derivedStateOf { listState.firstVisibleItemIndex > 0 } }
    val send = {
        if (canSend && dictation.phase == DictationPhase.IDLE) {
            chat.submit(address, awake, settings.personality, settings)
            if (chat.lines.isNotEmpty()) scrollScope.launch { listState.scrollToItem(0) }
        }
    }

    BoxWithConstraints(Modifier.fillMaxSize()) {
    val composerLimit = maxHeight * 0.5f
    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        WakeServerControl(address)
        if (chat.mode == "demo") {
            Text("Demo mode", style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.secondary, modifier = Modifier.padding(top = 6.dp))
        }
        Box(Modifier.weight(1f).fillMaxWidth()) {
            if (chat.lines.isEmpty()) {
                Column(Modifier.align(Alignment.CenterStart).widthIn(max = 420.dp).padding(end = 16.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    ScreenTitle("Start a conversation", if (awake) "Ask a question or share what’s on your mind."
                        else "Switch to Awake to chat while B7 is open.")
                }
            } else {
                LazyColumn(
                    state = listState,
                    reverseLayout = true,
                    modifier = Modifier.fillMaxSize().testTag("chat_history"),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                    contentPadding = PaddingValues(top = 12.dp, bottom = if (awayFromLatest) 60.dp else 8.dp),
                ) {
                    items(chat.lines.size) { position ->
                        MessageCard(chat.lines[chat.lines.lastIndex - position])
                    }
                }
                if (awayFromLatest) {
                    FilledTonalButton(
                        onClick = { scrollScope.launch { listState.scrollToItem(0) } },
                        modifier = Modifier.align(Alignment.BottomCenter),
                    ) { Text("Latest messages") }
                }
            }
        }

        if (chat.busy || chat.error.isNotEmpty()) {
            val failed = chat.error.isNotEmpty()
            Surface(
                color = if (failed) MaterialTheme.colorScheme.errorContainer else MaterialTheme.colorScheme.secondaryContainer,
                contentColor = if (failed) MaterialTheme.colorScheme.onErrorContainer else MaterialTheme.colorScheme.onSecondaryContainer,
                shape = MaterialTheme.shapes.medium,
                modifier = Modifier.fillMaxWidth().semantics { liveRegion = LiveRegionMode.Polite },
            ) {
                Text(if (failed) chat.error else "Sending message…", style = MaterialTheme.typography.bodyMedium,
                    modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp))
            }
        }

        Surface(
            color = MaterialTheme.colorScheme.surface,
            border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
            shape = MaterialTheme.shapes.large,
            modifier = Modifier.fillMaxWidth().padding(bottom = 8.dp).heightIn(max = composerLimit).verticalScroll(composerScroll),
        ) {
            Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                val listening = dictation.phase == DictationPhase.LISTENING
                val finishing = dictation.phase == DictationPhase.FINISHING
                val voiceStatus = when {
                    listening -> "Listening"
                    finishing -> "Finishing dictation"
                    dictation.notice.isNotEmpty() -> dictation.notice
                    spokenReplies -> speechNotice
                    else -> ""
                }
                if (voiceStatus.isNotEmpty()) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(voiceStatus, Modifier.weight(1f).semantics { liveRegion = LiveRegionMode.Polite },
                            style = MaterialTheme.typography.bodySmall)
                        if (listening || finishing) TextButton(onClick = dictation::cancel) { Text("Cancel dictation") }
                    }
                }
                if (dictation.partial.isNotEmpty()) {
                    Text(dictation.partial, style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 3)
                }
                Row(verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(2.dp)) {
                OutlinedTextField(
                    value = chat.message,
                    onValueChange = { chat.message = it },
                    enabled = awake && !chat.busy,
                    label = { Text("Message") },
                    placeholder = { Text(if (awake) "Ask B7" else "Wake B7 to chat") },
                    modifier = Modifier.weight(1f).testTag("chat_composer"),
                    shape = MaterialTheme.shapes.medium,
                    maxLines = 4,
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                    keyboardActions = KeyboardActions(onSend = { send() }),
                )
                val micLabel = if (listening) "Stop dictation" else "Start dictation"
                IconButton(onClick = tapMic, enabled = awake && !chat.busy &&
                    (listening || dictation.phase == DictationPhase.IDLE),
                    modifier = Modifier.size(48.dp).semantics { contentDescription = micLabel }) {
                    VoiceGlyph(microphone = true, active = listening)
                }
                IconToggleButton(checked = spokenReplies, onCheckedChange = toggleSpeech,
                    modifier = Modifier.size(48.dp).semantics {
                        contentDescription = "Spoken replies"
                        stateDescription = if (spokenReplies) "On" else "Off"
                    }) {
                    VoiceGlyph(microphone = false, active = spokenReplies)
                }
                Button(onClick = send, enabled = canSend, contentPadding = PaddingValues(horizontal = 10.dp),
                    modifier = Modifier.heightIn(min = 48.dp)) {
                    Text(if (chat.error.isNotEmpty() && chat.message.isNotBlank()) "Retry" else "Send", maxLines = 1)
                }
                }
            }
        }
    }
    }
}

@Composable
private fun WakeServerControl(address: String) {
    var status by remember(address) { mutableStateOf(HealthStatus.IDLE) }
    LaunchedEffect(address, status) {
        if (status == HealthStatus.WAKING) {
            val baseUrl = try {
                ChatApi.normalizeBaseUrl(address)
            } catch (_: IllegalArgumentException) {
                status = HealthStatus.UNAVAILABLE
                return@LaunchedEffect
            }
            status = BackendHealth.check(baseUrl)
        }
    }

    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton(
            enabled = status != HealthStatus.WAKING,
            onClick = { if (status != HealthStatus.WAKING) status = HealthStatus.WAKING },
        ) { Text("Wake Server") }
        Text(status.label, Modifier.weight(1f).semantics { liveRegion = LiveRegionMode.Polite },
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun VoiceGlyph(microphone: Boolean, active: Boolean) {
    val color = if (active) MaterialTheme.colorScheme.primary else LocalContentColor.current
    val emphasis by animateFloatAsState(if (microphone && active) 1.12f else 1f, label = "Voice control")
    Canvas(Modifier.size(24.dp)) {
        val unit = size.width / 24f
        val stroke = unit * 1.8f
        fun point(x: Float, y: Float) = Offset(x * unit, y * unit)
        fun line(x: Float, y: Float, a: Float, b: Float) =
            drawLine(color, point(x, y), point(a, b), stroke, cap = StrokeCap.Round)
        scale(emphasis) {
            if (microphone) {
                drawRoundRect(color, point(9f, 2f), Size(6 * unit, 11 * unit),
                    androidx.compose.ui.geometry.CornerRadius(3 * unit), style = Stroke(stroke))
                drawArc(color, 0f, 180f, false, point(5f, 6f), Size(14 * unit, 12 * unit), style = Stroke(stroke))
                line(12f, 18f, 12f, 22f)
                line(9f, 22f, 15f, 22f)
            } else {
                line(4f, 9f, 8f, 9f); line(4f, 9f, 4f, 15f); line(4f, 15f, 8f, 15f)
                line(8f, 9f, 13f, 5f); line(8f, 15f, 13f, 19f); line(13f, 5f, 13f, 19f)
                if (active) drawArc(color, -55f, 110f, false, point(9f, 5f), Size(12 * unit, 14 * unit), style = Stroke(stroke))
                else { line(17f, 10f, 21f, 14f); line(21f, 10f, 17f, 14f) }
            }
        }
    }
}

@Composable
private fun MessageCard(line: ChatLine) {
    val own = line.speaker == "You"
    val colors = MaterialTheme.colorScheme
    Row(Modifier.fillMaxWidth(), horizontalArrangement = if (own) Arrangement.End else Arrangement.Start) {
        Surface(
            modifier = Modifier.fillMaxWidth(if (own) 0.86f else 0.96f),
            color = if (own) colors.primaryContainer else colors.surfaceContainerLow,
            contentColor = if (own) colors.onPrimaryContainer else colors.onSurface,
            shape = MaterialTheme.shapes.large,
            border = if (!own) BorderStroke(1.dp, colors.outlineVariant) else null,
        ) {
            Column(Modifier.padding(horizontal = 16.dp, vertical = 13.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                Text(if (line.failed) "You · Not sent" else line.speaker,
                    style = MaterialTheme.typography.labelLarge,
                    color = when {
                        line.failed -> colors.error
                        own -> colors.onPrimaryContainer
                        else -> colors.secondary
                    })
                SelectionContainer { Text(line.text, style = MaterialTheme.typography.bodyLarge) }
            }
        }
    }
}
