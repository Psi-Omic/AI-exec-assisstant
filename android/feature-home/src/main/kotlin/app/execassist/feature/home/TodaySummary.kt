package app.execassist.feature.home

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import app.execassist.core.ui.Brand
import app.execassist.core.ui.StatChip
import app.execassist.core.ui.Tag
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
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
 * The top of the assistant screen: a colourful hero with the greeting and a big Talk button, a quick briefing
 * shortcut (morning briefing / evening review), coloured counts and what's urgent.
 */
@Composable
fun TodaySummary(
    onTalk: () -> Unit,
    onOpenTask: (String) -> Unit,
    onOpenTasks: () -> Unit,
    onOpenMeetings: () -> Unit,
    onOpenPlan: () -> Unit,
    onBriefing: (evening: Boolean) -> Unit = {},
    extra: @Composable () -> Unit = {},
) {
    val graph = LocalAppGraph.current
    val vm: HomeViewModel = viewModel(factory = viewModelFactory { initializer { HomeViewModel(graph) } })
    val s by vm.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { if (!s.loading) vm.refresh() }
    val hour = LocalTime.now().hour
    val evening = hour >= 17 || hour < 4

    Column(Modifier.fillMaxWidth()) {
        // Hero
        Column(Modifier.fillMaxWidth().padding(16.dp).clip(MaterialTheme.shapes.large)
            .background(if (evening) Brand.evening else Brand.hero).padding(20.dp)) {
            Text(LocalDate.now().format(DateTimeFormatter.ofPattern("EEEE, d MMMM")).uppercase(),
                style = MaterialTheme.typography.labelMedium, color = Color.White.copy(alpha = 0.8f))
            Text(greeting(), style = MaterialTheme.typography.headlineMedium, color = Color.White,
                modifier = Modifier.padding(top = 4.dp))
            Text(subtitle(s.today?.counts?.open, s.today?.counts?.meetings), style = MaterialTheme.typography.bodyMedium,
                color = Color.White.copy(alpha = 0.9f), modifier = Modifier.padding(top = 4.dp, bottom = 16.dp))
            Box(Modifier.fillMaxWidth().height(60.dp).clip(RoundedCornerShape(50)).background(Color.White)
                .clickable(onClick = onTalk), contentAlignment = Alignment.Center) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.size(30.dp).clip(CircleShape).background(Brand.talk))
                    Spacer(Modifier.width(12.dp))
                    Text("Talk to your assistant", style = MaterialTheme.typography.titleMedium, color = Brand.Indigo)
                }
            }
            Text(if (evening) "\u263D  Evening review" else "\u2600  Morning briefing",
                style = MaterialTheme.typography.labelLarge, color = Color.White,
                modifier = Modifier.padding(top = 12.dp).clip(RoundedCornerShape(50))
                    .background(Color.White.copy(alpha = 0.2f)).clickable { onBriefing(evening) }
                    .padding(horizontal = 14.dp, vertical = 8.dp))
        }
        extra()
        val today = s.today
        when {
            s.loading && today == null -> SectionCard("Today") {
                Text("Loading\u2026", color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            today == null -> SectionCard("Today", accent = MaterialTheme.colorScheme.error) {
                Text("Couldn't reach the server. It may be waking up; this can take up to a minute.",
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                TextButton(onClick = { vm.refresh() }) { Text("Try again") }
            }
            else -> {
                val c = today.counts
                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp),
                    horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    StatChip("${c.open}", "open", Brand.Indigo, Modifier.weight(1f), onOpenTasks)
                    StatChip("${c.overdue}", "overdue", if (c.overdue > 0) Brand.Pink else Brand.Teal, Modifier.weight(1f), onOpenTasks)
                    StatChip("${c.meetings}", "meetings", Brand.Coral, Modifier.weight(1f), onOpenMeetings)
                }
                nextMeeting(today.events.filter { !it.allDay }.map { it.title to it.start })?.let { (title, at) ->
                    SectionCard("Next meeting", accent = Brand.Coral) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(at, style = MaterialTheme.typography.titleLarge, color = Brand.Coral)
                            Spacer(Modifier.width(14.dp))
                            Text(title, style = MaterialTheme.typography.bodyLarge, maxLines = 2,
                                overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                        }
                    }
                }
                val urgent = (today.overdue + today.dueSoon + today.inProgress + today.highPriority)
                    .distinctBy { it.id }.take(4)
                SectionCard("Focus today", accent = Brand.Violet,
                    action = { TextButton(onClick = onOpenPlan) { Text("Plan my day") } }) {
                    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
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
    val (tag, color) = when {
        overdue -> "overdue" to Brand.Pink
        t.deadline != null -> "due ${shortDate(t.deadline!!)}" to Brand.Amber
        t.status == "In Progress" -> "in progress" to Brand.Sky
        else -> t.priority.lowercase() to Brand.Violet
    }
    Row(Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small).clickable(onClick = onClick)
        .background(MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.5f)).padding(horizontal = 12.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(8.dp).clip(CircleShape).background(color))
        Spacer(Modifier.width(10.dp))
        Text(t.title, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyLarge,
            modifier = Modifier.weight(1f))
        Spacer(Modifier.width(8.dp))
        Tag(tag, color)
    }
}

private fun shortDate(iso: String): String = runCatching {
    val d = LocalDate.parse(iso.take(10))
    when (d) {
        LocalDate.now() -> "today"
        LocalDate.now().plusDays(1) -> "tomorrow"
        else -> d.format(DateTimeFormatter.ofPattern("EEE d MMM"))
    }
}.getOrDefault(iso)

private fun subtitle(open: Int?, meetings: Int?): String = when {
    open == null -> "Here's your day at a glance."
    open == 0 && (meetings ?: 0) == 0 -> "A clear day. What do you want to get done?"
    else -> "${open} open task${if (open == 1) "" else "s"} and ${meetings ?: 0} meeting${if (meetings == 1) "" else "s"} today."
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
