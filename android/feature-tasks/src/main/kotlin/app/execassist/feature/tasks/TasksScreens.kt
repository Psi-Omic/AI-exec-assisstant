package app.execassist.feature.tasks

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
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
import app.execassist.core.ui.LabelValue
import app.execassist.core.ui.Loading
import app.execassist.domain.AppError
import app.execassist.domain.Format
import app.execassist.domain.NewTask
import app.execassist.domain.PRIORITIES
import app.execassist.domain.TaskItem
import app.execassist.domain.TaskStatus
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class TasksState(
    val loading: Boolean = true, val tasks: List<TaskItem> = emptyList(), val showClosed: Boolean = false,
    val query: String = "", val error: Throwable? = null, val duplicateOf: List<String>? = null,
    val pendingNew: NewTask? = null, val detail: TaskItem? = null,
)

class TasksViewModel(private val graph: AppGraph) : ViewModel() {
    private val _s = MutableStateFlow(TasksState())
    val state = _s.asStateFlow()

    init { load() }

    fun load() = viewModelScope.launch {
        try {
            val st = _s.value
            val list = io { graph.tasks.list(st.query, st.showClosed) }
            _s.update { it.copy(loading = false, tasks = list, error = null) }
        } catch (e: Exception) { _s.update { it.copy(loading = false, error = e) } }
    }

    fun setQuery(q: String) { _s.update { it.copy(query = q) }; load() }
    fun toggleClosed() { _s.update { it.copy(showClosed = !it.showClosed) }; load() }
    fun dismiss() = _s.update { it.copy(error = null, duplicateOf = null, pendingNew = null) }

    fun create(t: NewTask) = viewModelScope.launch {
        try {
            io { graph.tasks.create(t) }
            _s.update { it.copy(duplicateOf = null, pendingNew = null) }
            load()
        } catch (e: AppError) {
            if (e.code == "possible_duplicate") {
                @Suppress("UNCHECKED_CAST")
                val refs = (e.details["existing"] as? List<Map<String, Any?>>)?.map { m -> "${m["ref"]} ${m["title"]}" }
                    ?: emptyList()
                _s.update { it.copy(duplicateOf = refs, pendingNew = t) }
            } else _s.update { it.copy(error = e) }
        } catch (e: Exception) { _s.update { it.copy(error = e) } }
    }

    fun open(id: String) = viewModelScope.launch {
        try { val t = io { graph.tasks.get(id) }; _s.update { it.copy(detail = t) } } catch (e: Exception) { _s.update { it.copy(error = e) } }
    }

    fun update(id: String, changes: Map<String, Any?>) = viewModelScope.launch {
        try { val t = io { graph.tasks.update(id, changes) }; _s.update { it.copy(detail = t) }; load() }
        catch (e: Exception) { _s.update { it.copy(error = e) } }
    }

    fun toggleSubtask(taskId: String, subtaskId: String, done: Boolean) = viewModelScope.launch {
        try {
            io { graph.tasks.setSubtaskStatus(subtaskId, if (done) TaskStatus.COMPLETED else TaskStatus.NOT_STARTED) }
            open(taskId)
        } catch (e: Exception) { _s.update { it.copy(error = e) } }
    }

    fun addSubtask(taskId: String, title: String) = viewModelScope.launch {
        try { io { graph.tasks.addSubtask(taskId, title) }; open(taskId) } catch (e: Exception) { _s.update { it.copy(error = e) } }
    }

    fun delete(id: String) = viewModelScope.launch {
        try { io { graph.tasks.delete(id) }; _s.update { it.copy(detail = null) }; load() }
        catch (e: Exception) { _s.update { it.copy(error = e) } }
    }
}

@Composable
private fun tasksVm(): TasksViewModel {
    val graph = LocalAppGraph.current
    return viewModel(factory = viewModelFactory { initializer { TasksViewModel(graph) } })
}

@Composable
fun TasksScreen(onOpenTask: (String) -> Unit, onOpenPaywall: () -> Unit) {
    val vm = tasksVm()
    val s by vm.state.collectAsStateWithLifecycle()
    var creating by remember { mutableStateOf(false) }
    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            ErrorBanner(s.error, onDismiss = vm::dismiss, onUpgrade = onOpenPaywall, onRetry = { vm.load() })
            OutlinedTextField(s.query, vm::setQuery, label = { Text("Search tasks") }, singleLine = true,
                modifier = Modifier.fillMaxWidth().padding(16.dp, 8.dp))
            Row(Modifier.padding(horizontal = 16.dp)) {
                FilterChip(selected = s.showClosed, onClick = vm::toggleClosed, label = { Text("Show completed") })
            }
            if (s.loading) Loading() else if (s.tasks.isEmpty()) EmptyState("No tasks yet. Add one, or just tell the assistant.",
                Modifier.padding(16.dp))
            LazyColumn(Modifier.fillMaxSize()) {
                items(s.tasks, key = { it.id }) { t -> TaskRow(t) { onOpenTask(t.id) }; HorizontalDivider() }
            }
        }
        ExtendedFloatingActionButton(onClick = { creating = true }, modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp)) {
            Text("New task")
        }
    }
    if (creating) NewTaskDialog(onCreate = { vm.create(it); creating = false }, onDismiss = { creating = false })
    s.duplicateOf?.let { dups ->
        AlertDialog(onDismissRequest = vm::dismiss, title = { Text("Similar task exists") },
            text = { Text("You already have: " + (dups.joinToString().ifEmpty { "a very similar open task" }) +
                    ". Create a new one anyway?") },
            confirmButton = { Button(onClick = { s.pendingNew?.let { vm.create(it.copy(force = true)) } }) { Text("Create anyway") } },
            dismissButton = { TextButton(onClick = vm::dismiss) { Text("Keep existing") } })
    }
}

@Composable
private fun TaskRow(t: TaskItem, onClick: () -> Unit) {
    Column(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(16.dp, 10.dp)) {
        Row {
            Text(t.title, style = MaterialTheme.typography.bodyLarge, fontWeight = FontWeight.Medium, modifier = Modifier.weight(1f))
            Text(t.ref, style = MaterialTheme.typography.labelSmall)
        }
        Text(listOfNotNull(t.status, t.priority.takeIf { it != "Medium" }, t.deadline?.let { "due $it" },
            t.project?.name, "${t.percentComplete}%".takeIf { t.percentComplete > 0 }).joinToString(" · "),
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        if (t.percentComplete in 1..99) LinearProgressIndicator(progress = { t.percentComplete / 100f },
            modifier = Modifier.fillMaxWidth().padding(top = 4.dp))
    }
}

@Composable
private fun NewTaskDialog(onCreate: (NewTask) -> Unit, onDismiss: () -> Unit) {
    var title by remember { mutableStateOf("") }
    var deadline by remember { mutableStateOf("") }
    var hours by remember { mutableStateOf("") }
    var subtasks by remember { mutableStateOf("") }
    var priority by remember { mutableStateOf("Medium") }
    val deadlineOk = deadline.isBlank() || Regex("""\d{4}-\d{2}-\d{2}""").matches(deadline.trim())
    AlertDialog(onDismissRequest = onDismiss, title = { Text("New task") }, text = {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(title, { title = it }, label = { Text("Title") }, singleLine = true)
            OutlinedTextField(deadline, { deadline = it }, label = { Text("Deadline (YYYY-MM-DD, optional)") }, singleLine = true,
                isError = !deadlineOk)
            OutlinedTextField(hours, { hours = it }, label = { Text("Estimate in hours (optional)") }, singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal))
            OutlinedTextField(subtasks, { subtasks = it }, label = { Text("Subtasks, one per line (optional)") }, minLines = 2)
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                PRIORITIES.forEach { p -> FilterChip(selected = priority == p, onClick = { priority = p }, label = { Text(p) }) }
            }
        }
    }, confirmButton = {
        Button(enabled = title.isNotBlank() && deadlineOk, onClick = {
            onCreate(NewTask(title.trim(), priority = priority, deadline = deadline.trim().ifBlank { null },
                estimateMinutes = hours.toDoubleOrNull()?.let { (it * 60).toInt() },
                subtasks = subtasks.lines().map { it.trim() }.filter { it.isNotEmpty() }))
        }) { Text("Add") }
    }, dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } })
}

@Composable
fun TaskDetailScreen(taskId: String, onBack: () -> Unit, onOpenPaywall: () -> Unit) {
    val vm = tasksVm()
    val s by vm.state.collectAsStateWithLifecycle()
    LaunchedEffect(taskId) { vm.open(taskId) }
    val t = s.detail?.takeIf { it.id == taskId }
    if (t == null) { Loading(); return }
    var statusMenu by remember { mutableStateOf(false) }
    var newSub by remember { mutableStateOf("") }
    var confirmDelete by remember { mutableStateOf(false) }
    var percent by remember(t.id, t.percentComplete) { mutableStateOf(t.percentComplete.toFloat()) }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        ErrorBanner(s.error, onDismiss = vm::dismiss, onUpgrade = onOpenPaywall)
        TextButton(onClick = onBack) { Text("← Back") }
        Text(t.title, style = MaterialTheme.typography.headlineSmall)
        LabelValue("Reference", t.ref)
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("Status", Modifier.weight(1f))
            Box {
                OutlinedButton(onClick = { statusMenu = true }) { Text(t.status) }
                DropdownMenu(expanded = statusMenu, onDismissRequest = { statusMenu = false }) {
                    TaskStatus.ALL.forEach { st -> DropdownMenuItem(text = { Text(st) }, onClick = {
                        statusMenu = false; vm.update(t.id, mapOf("status" to st)) }) }
                }
            }
        }
        Text("Progress: ${percent.toInt()}%")
        Slider(value = percent, onValueChange = { percent = it }, valueRange = 0f..100f, steps = 19,
            onValueChangeFinished = { vm.update(t.id, mapOf("percent_complete" to percent.toInt())) })
        t.deadline?.let { LabelValue("Deadline", it) }
        t.plannedDate?.let { LabelValue("Planned", it + (t.plannedStart?.let { s -> " ${Format.hhmm(s)}" } ?: "")) }
        t.estimateMinutes?.let { LabelValue("Estimate", Format.minutes(it)) }
        if (t.actualMinutes > 0) LabelValue("Time spent", Format.minutes(t.actualMinutes))
        t.project?.let { LabelValue("Project", it.name) }
        t.nextAction?.let { LabelValue("Next action", it) }
        t.blocker?.let { LabelValue("Blocker", it) }
        t.target?.let { LabelValue("Target", it) }
        t.notes?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
        Text("Subtasks (${t.subtaskProgress})", fontWeight = FontWeight.SemiBold)
        t.subtasks.forEach { st ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Checkbox(checked = st.done, onCheckedChange = { vm.toggleSubtask(t.id, st.id, it) })
                Text(st.title)
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(newSub, { newSub = it }, label = { Text("Add subtask") }, singleLine = true, modifier = Modifier.weight(1f))
            TextButton(enabled = newSub.isNotBlank(), onClick = { vm.addSubtask(t.id, newSub.trim()); newSub = "" }) { Text("Add") }
        }
        TextButton(onClick = { confirmDelete = true }) { Text("Delete task", color = MaterialTheme.colorScheme.error) }
    }
    if (confirmDelete) AlertDialog(onDismissRequest = { confirmDelete = false }, title = { Text("Delete ${t.ref}?") },
        text = { Text("This permanently deletes the task and its subtasks.") },
        confirmButton = { Button(onClick = { vm.delete(t.id); confirmDelete = false; onBack() }) { Text("Delete") } },
        dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text("Cancel") } })
}
