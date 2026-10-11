package app.execassist.feature.chat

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
import androidx.compose.material3.Button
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
    val quota: Quota? = null, val phase: String? = null,
)

class ChatViewModel(private val graph: AppGraph) : ViewModel() {
    private val _s = MutableStateFlow(ChatState())
    val state = _s.asStateFlow()
    private var local = -1L

    init {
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

    fun dismiss() = _s.update { it.copy(error = null) }
}

@Composable
fun ChatScreen(startRoutine: String?, onOpenPaywall: () -> Unit) {
    val graph = LocalAppGraph.current
    val vm: ChatViewModel = viewModel(factory = viewModelFactory { initializer { ChatViewModel(graph) } })
    val s by vm.state.collectAsStateWithLifecycle()
    var input by remember { mutableStateOf("") }
    val list = rememberLazyListState()
    LaunchedEffect(startRoutine) { if (startRoutine != null) vm.startRoutine(startRoutine) }
    LaunchedEffect(s.messages.size) { if (s.messages.isNotEmpty()) list.animateScrollToItem(s.messages.size - 1) }

    Column(Modifier.fillMaxSize().imePadding()) {
        ErrorBanner(s.error, onDismiss = vm::dismiss, onUpgrade = onOpenPaywall)
        s.quota?.let { q ->
            Text("${q.remaining} of ${q.limit} AI messages left today", style = MaterialTheme.typography.labelSmall,
                modifier = Modifier.padding(16.dp, 4.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        LazyColumn(Modifier.weight(1f).fillMaxWidth(), state = list, contentPadding = androidx.compose.foundation.layout.PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (s.messages.isEmpty()) item {
                Text("Tell me what you need to get done, e.g. \"Finish the export model by Friday, about 4 hours, and break " +
                        "it into data cleaning, modelling and validation.\"", color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            items(s.messages, key = { it.id }) { m -> Bubble(m) }
        }
        if (s.sending) LinearProgressIndicator(Modifier.fillMaxWidth())
        Row(Modifier.fillMaxWidth().padding(8.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(input, { input = it }, placeholder = { Text("Message your assistant") }, modifier = Modifier.weight(1f),
                maxLines = 5)
            Button(onClick = { vm.send(input); input = "" }, enabled = input.isNotBlank() && !s.sending,
                modifier = Modifier.padding(start = 8.dp)) { Text("Send") }
        }
    }
}

@Composable
private fun Bubble(m: ChatMessage) {
    val mine = m.role == "user"
    Box(Modifier.fillMaxWidth(), contentAlignment = if (mine) Alignment.CenterEnd else Alignment.CenterStart) {
        Surface(color = if (mine) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceVariant,
            shape = MaterialTheme.shapes.large, modifier = Modifier.widthIn(max = 320.dp)) {
            Text(m.content, Modifier.padding(12.dp), style = MaterialTheme.typography.bodyMedium)
        }
    }
}
