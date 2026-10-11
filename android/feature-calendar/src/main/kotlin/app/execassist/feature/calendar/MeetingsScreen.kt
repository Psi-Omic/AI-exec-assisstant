package app.execassist.feature.calendar

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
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
import app.execassist.core.ui.EmptyState
import app.execassist.core.ui.ErrorBanner
import app.execassist.core.ui.Loading
import app.execassist.domain.Format
import app.execassist.domain.MeetingBrief
import app.execassist.domain.MeetingItem
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class MeetingsState(val loading: Boolean = true, val meetings: List<MeetingItem> = emptyList(),
                         val brief: MeetingBrief? = null, val error: Throwable? = null, val synced: Boolean = false)

class MeetingsViewModel(private val graph: AppGraph) : ViewModel() {
    private val _s = MutableStateFlow(MeetingsState())
    val state = _s.asStateFlow()

    init { load() }

    fun load() = viewModelScope.launch {
        try {
            if (graph.deviceCalendar.hasPermission()) graph.background.syncCalendarNow()
            val m = io { graph.calendar.upcomingMeetings(72) }
            _s.update { it.copy(loading = false, meetings = m, synced = graph.deviceCalendar.hasPermission()) }
        } catch (e: Exception) { _s.update { it.copy(loading = false, error = e) } }
    }

    fun brief(id: String) = viewModelScope.launch {
        try { val b = io { graph.calendar.brief(id) }; _s.update { it.copy(brief = b) } } catch (e: Exception) { _s.update { it.copy(error = e) } }
    }

    fun addNotes(id: String, notes: String) = viewModelScope.launch {
        try { io { graph.calendar.addNotes(id, notes) } } catch (e: Exception) { _s.update { it.copy(error = e) } }
    }

    fun closeBrief() = _s.update { it.copy(brief = null) }
    fun dismiss() = _s.update { it.copy(error = null) }
}

@Composable
fun MeetingsScreen(onOpenPaywall: () -> Unit, onConnectCalendar: () -> Unit) {
    val graph = LocalAppGraph.current
    val vm: MeetingsViewModel = viewModel(factory = viewModelFactory { initializer { MeetingsViewModel(graph) } })
    val s by vm.state.collectAsStateWithLifecycle()
    s.brief?.let { BriefView(it, onBack = vm::closeBrief, onSaveNotes = { n -> vm.addNotes(it.meeting.id, n) }); return }
    Column(Modifier.fillMaxSize()) {
        ErrorBanner(s.error, onDismiss = vm::dismiss, onUpgrade = onOpenPaywall, onRetry = { vm.load() })
        if (!s.loading && !s.synced) Column(Modifier.padding(16.dp)) {
            Text("Connect your phone's calendar so plans avoid meetings and you get briefings before them. " +
                    "We only read events; nothing is changed in your calendar.")
            Button(onClick = onConnectCalendar) { Text("Connect calendar") }
        }
        if (s.loading) Loading()
        else if (s.meetings.isEmpty()) EmptyState("No meetings in the next 3 days.", Modifier.padding(16.dp))
        LazyColumn {
            items(s.meetings, key = { it.id }) { m ->
                Column(Modifier.fillMaxWidth().clickable { vm.brief(m.id) }.padding(16.dp, 10.dp)) {
                    Text(m.title, fontWeight = FontWeight.Medium)
                    Text("${m.start.take(10)} ${Format.hhmm(m.start)}–${Format.hhmm(m.end)}" + (m.location?.let { " · $it" } ?: ""),
                        style = MaterialTheme.typography.bodySmall)
                    Text("Tap for a preparation brief (Pro)", style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.primary)
                }
                HorizontalDivider()
            }
        }
    }
}

@Composable
private fun BriefView(b: MeetingBrief, onBack: () -> Unit, onSaveNotes: (String) -> Unit) {
    var notes by remember { mutableStateOf("") }
    var saved by remember { mutableStateOf(false) }
    LaunchedEffect(b.meeting.id) { saved = false }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        TextButton(onClick = onBack) { Text("← Meetings") }
        Text(b.meeting.title, style = MaterialTheme.typography.headlineSmall)
        if (!b.foundContext) Text("Nothing related was found in your tasks, notes or documents, so there's no brief to show. " +
                "Nothing has been guessed.", color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(b.brief, style = MaterialTheme.typography.bodyMedium)
        Text("Items in [brackets] are references to your own records. Suggestions are labelled as such.",
            style = MaterialTheme.typography.labelSmall)
        OutlinedTextField(notes, { notes = it; saved = false }, label = { Text("Meeting notes (use 'Decision:' / 'Action:' lines)") },
            modifier = Modifier.fillMaxWidth(), minLines = 3)
        Button(enabled = notes.isNotBlank(), onClick = { onSaveNotes(notes); saved = true }) { Text(if (saved) "Saved" else "Save notes") }
    }
}
