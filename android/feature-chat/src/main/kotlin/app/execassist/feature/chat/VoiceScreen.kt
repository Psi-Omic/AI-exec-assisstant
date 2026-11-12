package app.execassist.feature.chat

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.speech.SpeechRecognizer
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import app.execassist.core.AppGraph
import app.execassist.core.ui.Brand
import app.execassist.core.LocalAppGraph
import app.execassist.core.io
import app.execassist.domain.AppError
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

enum class VoicePhase { Idle, Listening, Thinking, Speaking }

data class VoiceTurn(val mine: Boolean, val text: String)

data class VoiceState(
    val phase: VoicePhase = VoicePhase.Idle,
    val partial: String = "",
    val level: Float = 0f,
    val turns: List<VoiceTurn> = emptyList(),
    val hint: String? = "Tap the circle and start talking.",
)

/**
 * Hands-free conversation: listen -> send what was heard -> speak the reply -> listen again, until the user says
 * something like "that's all", stays silent, or taps to stop.
 */
class VoiceViewModel(private val graph: AppGraph, context: Context) : ViewModel() {
    private val engine = VoiceEngine(context)
    private val _s = MutableStateFlow(VoiceState())
    val state = _s.asStateFlow()
    val canListen get() = engine.canListen

    private val listener = object : VoiceEngine.Listener {
        override fun onReady() = _s.update { it.copy(phase = VoicePhase.Listening, hint = null) }
        override fun onLevel(level: Float) = _s.update { it.copy(level = level) }
        override fun onPartial(text: String) = _s.update { it.copy(partial = text) }
        override fun onFinal(text: String) = heard(text)
        override fun onError(code: Int) {
            val hint = when (code) {
                SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "I didn't catch that. Tap to talk."
                SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "Microphone access is off for Exec Assistant."
                SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT -> "Speech recognition needs a connection. Tap to retry."
                SpeechRecognizer.ERROR_CLIENT -> "This phone has no speech recognizer available."
                else -> "Something interrupted listening. Tap to talk."
            }
            _s.update { it.copy(phase = VoicePhase.Idle, partial = "", level = 0f, hint = hint) }
        }
    }

    fun listen() {
        engine.stopSpeaking()
        _s.update { it.copy(phase = VoicePhase.Listening, partial = "", hint = null) }
        engine.listen(listener)
    }

    /** The big circle: idle -> listen; listening -> finish now; speaking -> interrupt and listen. */
    fun tap() = when (_s.value.phase) {
        VoicePhase.Idle -> listen()
        VoicePhase.Listening -> engine.stopListening()
        VoicePhase.Speaking -> listen()
        VoicePhase.Thinking -> Unit
    }

    fun pause() {
        engine.cancelListening()
        engine.stopSpeaking()
        _s.update { it.copy(phase = VoicePhase.Idle, partial = "", level = 0f, hint = "Tap the circle to keep talking.") }
    }

    /** Read out the morning briefing (then listen for the plan) or the evening recap (then listen for the review). */
    fun briefing(evening: Boolean = false) {
        engine.cancelListening()
        _s.update { it.copy(phase = VoicePhase.Thinking, hint = null) }
        viewModelScope.launch {
            try {
                val r = io { if (evening) graph.assistant.eveningBriefing() else graph.assistant.briefing() }
                say(r.reply, thenListen = true)
            } catch (e: Exception) {
                val msg = (e as? AppError)?.message
                    ?: "${if (evening) "Good evening" else "Good morning"}. I couldn't reach the server for your briefing yet."
                say(msg, thenListen = false)
            }
        }
    }

    private fun heard(text: String) {
        _s.update { it.copy(partial = "", level = 0f) }
        if (text.isBlank()) { listener.onError(SpeechRecognizer.ERROR_NO_MATCH); return }
        if (VoiceEngine.isGoodbye(text)) {
            _s.update { it.copy(turns = it.turns + VoiceTurn(true, text)) }
            say("Okay.", thenListen = false)
            return
        }
        _s.update { it.copy(phase = VoicePhase.Thinking, turns = it.turns + VoiceTurn(true, text)) }
        viewModelScope.launch {
            try {
                val reply = io { graph.assistant.send(text, voice = true) }
                say(reply.reply, thenListen = true)
            } catch (e: Exception) {
                val msg = (e as? AppError)?.message ?: "Sorry, I couldn't reach the assistant. Please try again."
                say(msg, thenListen = false)
            }
        }
    }

    private fun say(text: String, thenListen: Boolean) {
        _s.update { it.copy(phase = VoicePhase.Speaking, turns = it.turns + VoiceTurn(false, text)) }
        engine.speak(text) {
            if (thenListen && _s.value.phase == VoicePhase.Speaking) listen()
            else _s.update { it.copy(phase = VoicePhase.Idle, hint = "Tap the circle to talk again.") }
        }
    }

    override fun onCleared() = engine.release()
}

private fun hasMic(context: Context) =
    context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

@Composable
fun VoiceScreen(onClose: () -> Unit, onType: () -> Unit, briefing: String? = null) {
    val graph = LocalAppGraph.current
    val context = LocalContext.current
    val vm: VoiceViewModel = viewModel(factory = viewModelFactory { initializer { VoiceViewModel(graph, context.applicationContext) } })
    val s by vm.state.collectAsStateWithLifecycle()
    var micGranted by remember { mutableStateOf(hasMic(context)) }
    var micDenied by remember { mutableStateOf(false) }
    val askMic = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        micGranted = ok
        micDenied = !ok
        if (ok && vm.state.value.phase == VoicePhase.Idle) vm.listen()
    }
    // Start straight away: opening voice mode means "I want to talk" (or, in the morning, "brief me").
    LaunchedEffect(Unit) {
        if (briefing != null) {
            vm.briefing(evening = briefing == "evening")
            if (!micGranted) askMic.launch(Manifest.permission.RECORD_AUDIO)
        } else if (micGranted) vm.listen() else askMic.launch(Manifest.permission.RECORD_AUDIO)
    }
    LifecycleEventEffect(Lifecycle.Event.ON_STOP) { vm.pause() }

    val pulse by animateFloatAsState(if (s.phase == VoicePhase.Listening) 1f + 0.35f * s.level else 1f, label = "pulse")
    val orbColors = when (s.phase) {
        VoicePhase.Listening -> listOf(Brand.Indigo, Brand.Violet, Brand.Pink)
        VoicePhase.Thinking -> listOf(Brand.Teal, Brand.Sky)
        VoicePhase.Speaking -> listOf(Brand.Pink, Brand.Coral, Brand.Amber)
        VoicePhase.Idle -> listOf(Brand.Indigo.copy(alpha = 0.55f), Brand.Violet.copy(alpha = 0.55f))
    }
    val status = when (s.phase) {
        VoicePhase.Listening -> "Listening…"
        VoicePhase.Thinking -> "Thinking…"
        VoicePhase.Speaking -> "Speaking · tap to interrupt"
        VoicePhase.Idle -> s.hint ?: "Tap to talk"
    }
    val list = rememberLazyListState()
    LaunchedEffect(s.turns.size) { if (s.turns.isNotEmpty()) list.animateScrollToItem(s.turns.size - 1) }

    Column(Modifier.fillMaxSize().padding(16.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            TextButton(onClick = { vm.pause(); onClose() }) { Text("Close") }
            TextButton(onClick = { vm.pause(); onType() }) { Text("Type instead") }
        }
        LazyColumn(Modifier.weight(1f).fillMaxWidth(), state = list, verticalArrangement = Arrangement.spacedBy(8.dp)) {
            items(s.turns.takeLast(12)) { t ->
                Box(Modifier.fillMaxWidth(), contentAlignment = if (t.mine) Alignment.CenterEnd else Alignment.CenterStart) {
                    Text(t.text, Modifier.clip(MaterialTheme.shapes.medium)
                        .background(if (t.mine) Brand.soft(Brand.Indigo) else MaterialTheme.colorScheme.surfaceVariant)
                        .padding(horizontal = 14.dp, vertical = 10.dp),
                        style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.onSurface)
                }
            }
        }
        if (s.partial.isNotBlank()) {
            Text(s.partial, Modifier.padding(vertical = 8.dp), style = MaterialTheme.typography.titleMedium,
                fontStyle = FontStyle.Italic, textAlign = TextAlign.Center)
        }
        when {
            micDenied && !micGranted -> {
                Text("Exec Assistant needs the microphone to hear you. Your voice is turned into text by your phone; " +
                        "the app never stores audio.", textAlign = TextAlign.Center, modifier = Modifier.padding(16.dp))
                Button(onClick = {
                    context.startActivity(Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.fromParts("package", context.packageName, null)))
                }) { Text("Open app settings") }
            }
            !vm.canListen -> Text("This phone has no speech recognizer. Install or enable Google's speech services, " +
                    "or tap Type instead.", textAlign = TextAlign.Center, modifier = Modifier.padding(16.dp))
            else -> {
                Box(Modifier.padding(24.dp).size(150.dp), contentAlignment = Alignment.Center) {
                    // soft halo + gradient orb
                    Box(Modifier.size(150.dp).scale(pulse * 1.05f).clip(CircleShape)
                        .background(Brush.radialGradient(listOf(orbColors.first().copy(alpha = 0.35f), Color.Transparent))))
                    Box(Modifier.size(120.dp).scale(pulse).clip(CircleShape).background(Brush.linearGradient(orbColors))
                        .clickable(enabled = micGranted) { vm.tap() })
                }
                Text(status, style = MaterialTheme.typography.titleMedium, textAlign = TextAlign.Center)
            }
        }
        Spacer(Modifier.height(24.dp))
    }
}
