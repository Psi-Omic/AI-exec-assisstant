package app.execassist.feature.home

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import app.execassist.core.LocalAppGraph
import app.execassist.core.ui.EmptyState
import app.execassist.core.ui.ErrorBanner
import app.execassist.core.ui.Loading
import app.execassist.core.ui.SectionCard
import app.execassist.domain.Format
import app.execassist.domain.PlanSelection
import app.execassist.domain.ReviewEntry
import app.execassist.domain.ReviewOutcome
import app.execassist.domain.TaskItem

@Composable
fun HomeScreen(
    onOpenChat: (startRoutine: String?) -> Unit,
    onOpenPaywall: () -> Unit,
    onOpenTask: (String) -> Unit,
    permissionPrompts: @Composable () -> Unit,
) {
    val graph = LocalAppGraph.current
    val vm: HomeViewModel = viewModel(factory = viewModelFactory { initializer { HomeViewModel(graph) } })
    val s by vm.state.collectAsStateWithLifecycle()
    var planning by remember { mutableStateOf(false) }
    var reviewing by remember { mutableStateOf(false) }
    // The ViewModel outlives tab switches; retry automatically when coming back after a failed load.
    LaunchedEffect(Unit) { if (vm.state.value.today == null && !vm.state.value.loading) vm.refresh() }

    if (s.loading) { Loading(); return }
    val today = s.today
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        ErrorBanner(s.error, onDismiss = vm::dismiss, onUpgrade = onOpenPaywall, onRetry = { vm.refresh() })
        s.message?.let { Text(it, Modifier.padding(16.dp, 4.dp), color = MaterialTheme.colorScheme.primary) }
        if (today == null) {
            EmptyState("Couldn't load today. The server may be waking up; try again in a moment.")
            Button(onClick = { vm.refresh() }, modifier = Modifier.padding(16.dp, 4.dp)) { Text("Retry") }
            return@Column
        }
        Text("${today.weekday}", style = MaterialTheme.typography.headlineSmall, modifier = Modifier.padding(16.dp, 12.dp, 16.dp, 0.dp))
        Text("${today.counts.open} open · ${today.counts.overdue} overdue · ${today.counts.meetings} meetings · " +
                "${today.counts.dueThisWeek} due this week", style = MaterialTheme.typography.bodyMedium,
            modifier = Modifier.padding(horizontal = 16.dp))
        permissionPrompts()

        val pro = s.features?.isPro == true
        SectionCard("Plan your day") {
            if (pro) {
                Text("Your assistant reviews deadlines and your calendar, then proposes time blocks.")
                Button(onClick = { onOpenChat("morning") }) { Text("Start morning check-in") }
                OutlinedButton(onClick = { planning = true }) { Text("Quick plan without AI") }
            } else {
                Text("Pick up to ${s.features?.limits?.get("plan_tasks_per_day") ?: 3} tasks and we'll fit them around your meetings.")
                Button(onClick = { planning = true }, enabled = s.openTasks.isNotEmpty()) { Text("Plan my day") }
                TextButton(onClick = onOpenPaywall) { Text("AI morning routine is part of Pro") }
            }
        }

        SectionCard("Schedule") {
            val rows = today.events.filter { !it.allDay }.map { Triple(it.start, it.end, "Meeting · ${it.title}") } +
                today.timeBlocks.map { Triple(it.start, it.end, "${it.title ?: ""} ${it.taskRef?.let { r -> "[$r]" } ?: ""}" +
                    if (it.status != "Planned") " (${it.status.lowercase()})" else "") }
            if (rows.isEmpty()) EmptyState(if (today.calendarLastSynced == null) "No plan yet. Connect your calendar in Settings so plans avoid your meetings." else "Nothing scheduled yet.")
            rows.sortedBy { it.first }.forEach { (st, en, label) ->
                Row { Text("${Format.hhmm(st)}–${Format.hhmm(en)}", Modifier.width(96.dp), fontWeight = FontWeight.Medium); Text(label) }
            }
            today.events.filter { it.allDay }.forEach { Text("All day · ${it.title}") }
            today.conflicts?.takeIf { it.isNotEmpty() }?.let { c ->
                Text("Conflicts", color = MaterialTheme.colorScheme.error, fontWeight = FontWeight.SemiBold)
                c.forEach { Text("${it.a} overlaps ${it.b} (${Format.hhmm(it.from)}–${Format.hhmm(it.to)})") }
            }
        }

        if (today.overdue.isNotEmpty() || today.dueSoon.isNotEmpty()) SectionCard("Deadlines") {
            (today.overdue + today.dueSoon.filter { d -> today.overdue.none { it.id == d.id } }).take(8).forEach { t ->
                TextButton(onClick = { onOpenTask(t.id) }) {
                    Text("${t.title} · ${if (t in today.overdue) "overdue, " else ""}due ${t.deadline}",
                        color = if (t in today.overdue) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
                }
            }
        }

        SectionCard("Evening review") {
            Text("Record what got done so tomorrow's plan starts from reality.")
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { reviewing = true }, enabled = today.plannedForDay.isNotEmpty() || today.timeBlocks.isNotEmpty() ||
                        s.openTasks.isNotEmpty()) { Text("Review today") }
                if (pro) OutlinedButton(onClick = { onOpenChat("evening") }) { Text("Talk it through") }
            }
        }
        Spacer(Modifier.height(24.dp))
    }

    if (planning) PlanDialog(s.openTasks, s.features?.limits?.get("plan_tasks_per_day") ?: 3, s.proposal, s.busy,
        onPropose = vm::propose, onConfirm = { vm.confirm(); planning = false },
        onDismiss = { vm.discardProposal(); planning = false })
    if (reviewing) {
        val candidates = (today?.plannedForDay.orEmpty() + s.openTasks.filter { it.status == "In Progress" }).distinctBy { it.id }
            .ifEmpty { s.openTasks.take(5) }
        ReviewDialog(candidates, onSubmit = { vm.review(it); reviewing = false }, onDismiss = { reviewing = false })
    }
    if (s.suggestions.isNotEmpty()) AlertDialog(
        onDismissRequest = vm::dismissSuggestions,
        title = { Text("Move unfinished work?") },
        text = { Column { s.suggestions.forEach { Text("${it.title} → ${it.suggestedDate}" + (it.warning?.let { w -> "\n⚠ $w" } ?: "")) }
            Text("Suggestion only. Deadlines are never changed.", style = MaterialTheme.typography.bodySmall) } },
        confirmButton = { Button(onClick = { vm.acceptReschedule(s.suggestions) }) { Text("Move") } },
        dismissButton = { TextButton(onClick = vm::dismissSuggestions) { Text("Not now") } })
}

@Composable
private fun PlanDialog(
    tasks: List<TaskItem>, cap: Int, proposal: app.execassist.domain.PlanProposal?, busy: Boolean,
    onPropose: (List<PlanSelection>) -> Unit, onConfirm: () -> Unit, onDismiss: () -> Unit,
) {
    val selected = remember { mutableStateMapOf<String, Int>() } // ref -> minutes
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(if (proposal == null) "What do you want to work on?" else "Proposed plan") },
        text = {
            if (proposal == null) LazyColumn(Modifier.height(360.dp)) {
                items(tasks, key = { it.id }) { t ->
                    val mins = selected[t.ref]
                    Column(Modifier.fillMaxWidth()) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Checkbox(checked = mins != null, enabled = mins != null || selected.size < cap, onCheckedChange = {
                                if (it) selected[t.ref] = t.estimateMinutes?.coerceIn(15, 240) ?: 60 else selected.remove(t.ref) })
                            Text(t.title, Modifier.weight(1f))
                        }
                        if (mins != null) Row(verticalAlignment = Alignment.CenterVertically) {
                            Slider(value = mins.toFloat(), onValueChange = { selected[t.ref] = (it / 15).toInt() * 15 },
                                valueRange = 15f..300f, modifier = Modifier.weight(1f))
                            Text(Format.minutes(mins), Modifier.width(64.dp))
                        }
                    }
                }
            } else Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                proposal.blocks.forEach { Text("${Format.hhmm(it.start)}–${Format.hhmm(it.end)}  ${it.title}") }
                proposal.unscheduled.forEach { Text("Not scheduled: ${it.title} (${it.reason})", color = MaterialTheme.colorScheme.error) }
                proposal.notes.forEach { Text(it, style = MaterialTheme.typography.bodySmall) }
                Text("Keeps ${proposal.freeMinutes - proposal.capacityMinutes} min free for interruptions.",
                    style = MaterialTheme.typography.bodySmall)
            }
        },
        confirmButton = {
            if (proposal == null) Button(enabled = selected.isNotEmpty() && !busy, onClick = {
                onPropose(selected.map { (ref, m) -> PlanSelection(ref, m) }) }) { Text("Propose") }
            else Button(enabled = proposal.blocks.isNotEmpty() && !busy, onClick = onConfirm) { Text("Save plan") }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } })
}

@Composable
private fun ReviewDialog(tasks: List<TaskItem>, onSubmit: (List<ReviewEntry>) -> Unit, onDismiss: () -> Unit) {
    val outcomes = remember { mutableStateMapOf<String, ReviewOutcome>() }
    val percents = remember { mutableStateMapOf<String, Int>() }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("How did today go?") },
        text = {
            LazyColumn(Modifier.height(420.dp)) {
                items(tasks, key = { it.id }) { t ->
                    Column(Modifier.padding(vertical = 6.dp)) {
                        Text(t.title, fontWeight = FontWeight.Medium)
                        Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                            listOf(ReviewOutcome.COMPLETED, ReviewOutcome.PARTIAL, ReviewOutcome.NOT_STARTED, ReviewOutcome.BLOCKED).forEach { o ->
                                FilterChip(selected = outcomes[t.ref] == o, onClick = { outcomes[t.ref] = o }, label = { Text(o.label) })
                            }
                        }
                        if (outcomes[t.ref] == ReviewOutcome.PARTIAL) {
                            val p = percents[t.ref] ?: maxOf(t.percentComplete, 50)
                            Slider(value = p.toFloat(), onValueChange = { percents[t.ref] = it.toInt() }, valueRange = 5f..95f)
                            Text("About $p% done", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
        },
        confirmButton = { Button(enabled = outcomes.isNotEmpty(), onClick = {
            onSubmit(outcomes.map { (ref, o) -> ReviewEntry(ref, o, percents[ref]) }) }) { Text("Save review") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } })
}
