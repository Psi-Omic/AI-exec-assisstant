package app.execassist.feature.home

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import app.execassist.core.LocalAppGraph
import app.execassist.core.ui.SectionCard
import app.execassist.domain.TaskItem
import java.time.LocalTime
import java.time.OffsetDateTime

/**
 * The top of the assistant screen: a big Talk button and a glance at today (open tasks, what's urgent, the next
 * meeting). Everything else is one tap away or simply asked for.
 */
@Composable
fun TodaySummary(
    onTalk: () -> Unit,
    onOpenTask: (String) -> Unit,
    onOpenTasks: () -> Unit,
    onOpenMeetings: () -> Unit,
    onOpenPlan: () -> Unit,
    extra: @Composable () -> Unit = {},
) {
    val graph = LocalAppGraph.current
    val vm: HomeViewModel = viewModel(factory = viewModelFactory { initializer { HomeViewModel(graph) } })
    val s by vm.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { if (!s.loading) vm.refresh() }

    Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
        Text(greeting(), style = MaterialTheme.typography.headlineSmall, modifier = Modifier.padding(top = 16.dp))
        Button(onClick = onTalk, modifier = Modifier.padding(16.dp).fillMaxWidth().height(64.dp)) {
            Text("Talk to your assistant", style = MaterialTheme.typography.titleMedium)
        }
        extra()
        val today = s.today
        SectionCard("Today", action = { TextButton(onClick = onOpenPlan) { Text("Plan my day") } }) {
            when {
                s.loading -> Text("Loading…", color = MaterialTheme.colorScheme.onSurfaceVariant)
                today == null -> {
                    Text("Couldn't reach the server. It may be waking up; this can take up to a minute.",
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                    TextButton(onClick = { vm.refresh() }) { Text("Try again") }
                }
                else -> {
                    val c = today.counts
                    Text("${c.open} open · ${c.overdue} overdue · ${c.meetings} meetings today",
                        style = MaterialTheme.typography.bodyMedium)
                    nextMeeting(today.events.filter { !it.allDay }.map { it.title to it.start })?.let { (title, at) ->
                        Text("Next: $title at $at", style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.primary)
                    }
                    val urgent = (today.overdue + today.dueSoon + today.inProgress + today.highPriority)
                        .distinctBy { it.id }.take(3)
                    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        urgent.forEach { t -> TaskLine(t, today.overdue.any { it.id == t.id }) { onOpenTask(t.id) } }
                    }
                    if (urgent.isEmpty()) Text("Nothing urgent. Tell me what you want to get done.",
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Row {
                        TextButton(onClick = onOpenTasks) { Text("All tasks") }
                        TextButton(onClick = onOpenMeetings) { Text("Meetings") }
                    }
                }
            }
        }
    }
}

@Composable
private fun TaskLine(t: TaskItem, overdue: Boolean, onClick: () -> Unit) {
    val due = when {
        overdue -> "overdue"
        t.deadline != null -> "due ${t.deadline}"
        else -> t.status.lowercase()
    }
    Text("• ${t.title} ($due)", maxLines = 1, overflow = TextOverflow.Ellipsis,
        color = if (overdue) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
        modifier = Modifier.fillMaxWidth().clickable(onClick = onClick).padding(vertical = 2.dp))
}

private fun greeting(): String = when (LocalTime.now().hour) {
    in 4..11 -> "Good morning"
    in 12..16 -> "Good afternoon"
    else -> "Good evening"
}

/** First meeting that hasn't ended yet, as (title, "HH:MM"). */
private fun nextMeeting(events: List<Pair<String, String>>): Pair<String, String>? {
    val now = OffsetDateTime.now()
    return events.mapNotNull { (title, start) -> runCatching { title to OffsetDateTime.parse(start) }.getOrNull() }
        .filter { it.second.isAfter(now.minusMinutes(30)) }
        .minByOrNull { it.second }
        ?.let { (title, at) -> title to "%02d:%02d".format(at.atZoneSameInstant(java.time.ZoneId.systemDefault()).hour,
            at.atZoneSameInstant(java.time.ZoneId.systemDefault()).minute) }
}
