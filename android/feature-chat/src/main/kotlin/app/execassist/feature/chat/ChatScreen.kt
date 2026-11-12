package app.execassist.feature.chat

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import app.execassist.core.ui.Brand
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.RadioButton
import androidx.compose.material3.TextButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import app.execassist.core.AppGraph
import app.execassist.core.LocalAppGraph
import app.execassist.core.io
import app.execassist.core.ui.ErrorBanner
import app.execassist.domain.ChatMessage
import app.execassist.domain.Quota
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class ChatState(
    val messages: List<ChatMessage> = emptyList(), val sending: Boolean = false, val error: Throwable? = null,
    val quota: Quota? = null, val phase: String? = null, val notice: String? = null,
)

class ChatViewModel(private val graph: AppGraph) : ViewModel() {
    private val _s = MutableStateFlow(ChatState())
    val state = _s.asStateFlow()
    private var local = -1L

    init { reload() }

    /** Reload the conversation, e.g. after talking in voice mode. */
    fun reload() {
        if (_s.value.sending) return
        viewModelScope.launch {
            try { _s.update { it.copy(messages = io { graph.assistant.history() }) } } catch (e: Exception) { _s.update { it.copy(error = e) } }
        }
    }

    private fun append(role: String, text: String) = _s.update {
        it.copy(messages = it.messages + ChatMessage(local--, role, text, ""))
    }

    fun send(text: String) {
        if (text.isBlank() || _s.value.sending) return
        append("user", text.trim())
        _s.update { it.copy(sending = true, error = null) }
        viewModelScope.launch {
            try {
                val r = io { graph.assistant.send(text.trim()) }
                append("assistant", r.reply)
                _s.update { it.copy(quota = r.dayQuota ?: it.quota, phase = r.workflowPhase) }
            } catch (e: Exception) {
                _s.update { it.copy(error = e) }
            }
            _s.update { it.copy(sending = false) }
        }
    }

    /** Pro routines: the opener is generated server-side from the user's data (no model call). */
    fun startRoutine(kind: String) = viewModelScope.launch {
        _s.update { it.copy(sending = true, error = null) }
        try {
            val r = io { if (kind == "evening") graph.assistant.startEvening() else graph.assistant.startMorning() }
            append("assistant", r.reply)
            _s.update { it.copy(phase = r.workflowPhase) }
        } catch (e: Exception) { _s.update { it.copy(error = e) } }
        _s.update { it.copy(sending = false) }
    }

    fun report(m: ChatMessage, reason: String) = viewModelScope.launch {
        try {
            io { graph.assistant.report(m.id, m.content, reason) }
            _s.update { it.copy(notice = "Thanks - your report was sent.") }
        } catch (e: Exception) { _s.update { it.copy(error = e) } }
    }

    fun dismiss() = _s.update { it.copy(error = null, notice = null) }
}

@Composable
fun ChatScreen(startRoutine: String?, onOpenPaywall: () -> Unit, onOpenVoice: () -> Unit = {},
               header: @Composable () -> Unit = {}) {
    val graph = LocalAppGraph.current
    val vm: ChatViewModel = viewModel(factory = viewModelFactory { initializer { ChatViewModel(graph) } })
    val s by vm.state.collectAsStateWithLifecycle()
    var input by remember { mutableStateOf("") }
    val list = rememberLazyListState()
    LaunchedEffect(startRoutine) { if (startRoutine != null) vm.startRoutine(startRoutine) else vm.reload() }
    // Open on the summary and Talk button; only follow the conversation as new messages arrive.
    var seen by remember { mutableStateOf(-1) }
    LaunchedEffect(s.messages.size) {
        if (seen >= 0 && s.messages.size > seen) list.animateScrollToItem(s.messages.size)
        if (s.messages.isNotEmpty()) seen = s.messages.size
    }
    var reporting by remember { mutableStateOf<ChatMessage?>(null) }
    reporting?.let { m -> ReportDialog(onDismiss = { reporting = null }, onSend = { reason -> vm.report(m, reason); reporting = null }) }

    Column(Modifier.fillMaxSize().imePadding()) {
        ErrorBanner(s.error, onDismiss = vm::dismiss, onUpgrade = onOpenPaywall)
        s.notice?.let { Text(it, Modifier.padding(16.dp, 4.dp), color = MaterialTheme.colorScheme.primary) }
        s.quota?.let { q ->
            Text("${q.remaining} of ${q.limit} AI messages left today", style = MaterialTheme.typography.labelSmall,
                modifier = Modifier.padding(16.dp, 4.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        LazyColumn(Modifier.weight(1f).fillMaxWidth(), state = list, contentPadding = androidx.compose.foundation.layout.PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)) {
            item { header() }
            if (s.messages.isEmpty()) item {
                Text("Tell me what you need to get done, e.g. \"Finish the export model by Friday, about 4 hours, and break " +
                        "it into data cleaning, modelling and validation.\"", color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            items(s.messages, key = { it.id }) { m -> Bubble(m, onReport = { reporting = m }) }
        }
        if (s.sending) LinearProgressIndicator(Modifier.fillMaxWidth())
        Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(input, { input = it }, placeholder = { Text("Message your assistant") }, modifier = Modifier.weight(1f),
                maxLines = 5, shape = RoundedCornerShape(28.dp))
            val talk = input.isBlank()
            Box(Modifier.padding(start = 10.dp).size(54.dp).clip(CircleShape)
                .background(if (s.sending) Brush.horizontalGradient(listOf(Color.Gray, Color.Gray)) else Brand.talk)
                .clickable(enabled = !s.sending) { if (talk) onOpenVoice() else { vm.send(input); input = "" } },
                contentAlignment = Alignment.Center) {
                Text(if (talk) "\uD83C\uDF99" else "\u27A4", color = Color.White, style = MaterialTheme.typography.titleLarge)
            }
        }
    }
}

@Composable
private fun Bubble(m: ChatMessage, onReport: () -> Unit) {
    val mine = m.role == "user"
    Box(Modifier.fillMaxWidth(), contentAlignment = if (mine) Alignment.CenterEnd else Alignment.CenterStart) {
        Column(horizontalAlignment = if (mine) Alignment.End else Alignment.Start) {
            val shape = RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp,
                bottomStart = if (mine) 20.dp else 6.dp, bottomEnd = if (mine) 6.dp else 20.dp)
            Box(Modifier.widthIn(max = 320.dp).clip(shape)
                .then(if (mine) Modifier.background(Brand.talk) else Modifier.background(MaterialTheme.colorScheme.surface))) {
                Text(m.content, Modifier.padding(horizontal = 14.dp, vertical = 10.dp), style = MaterialTheme.typography.bodyMedium,
                    color = if (mine) Color.White else MaterialTheme.colorScheme.onSurface)
            }
            // Google Play requires a way to report AI-generated content from inside the app.
            if (!mine) TextButton(onClick = onReport) {
                Text("Report", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

@Composable
private fun ReportDialog(onDismiss: () -> Unit, onSend: (String) -> Unit) {
    val reasons = listOf("offensive" to "Offensive or inappropriate", "harmful" to "Harmful or dangerous",
        "inaccurate" to "Wrong or misleading", "other" to "Something else")
    var chosen by remember { mutableStateOf("offensive") }
    AlertDialog(onDismissRequest = onDismiss, title = { Text("Report this reply") },
        text = {
            Column {
                reasons.forEach { (key, label) ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        RadioButton(selected = chosen == key, onClick = { chosen = key }); Text(label)
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = { onSend(chosen) }) { Text("Send report") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } })
}
