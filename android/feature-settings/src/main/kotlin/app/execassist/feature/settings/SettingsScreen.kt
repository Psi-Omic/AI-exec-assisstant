package app.execassist.feature.settings

import android.content.Intent
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import app.execassist.core.AppGraph
import app.execassist.core.LocalAppGraph
import app.execassist.core.io
import app.execassist.core.ui.ErrorBanner
import app.execassist.core.ui.SectionCard
import app.execassist.domain.AiCheck
import app.execassist.domain.Entitlement
import app.execassist.domain.GoogleSheetStatus
import app.execassist.domain.UsageSummary
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class SettingsState(
    val prefs: Map<String, String> = emptyMap(), val entitlement: Entitlement? = null, val usage: UsageSummary? = null,
    val error: Throwable? = null, val message: String? = null, val exportJson: String? = null,
    val sheet: GoogleSheetStatus? = null, val check: AiCheck? = null, val checking: Boolean = false,
)

class SettingsViewModel(private val graph: AppGraph) : ViewModel() {
    private val _s = MutableStateFlow(SettingsState())
    val state = _s.asStateFlow()

    init { load() }

    fun load() = viewModelScope.launch {
        try {
            val p = io { graph.account.preferences() }
            val e = io { graph.subscriptions.status() }
            val u = io { graph.subscriptions.usage() }
            _s.update { it.copy(prefs = p, entitlement = e, usage = u) }
        } catch (e: Exception) { _s.update { it.copy(error = e) } }
        refreshSheet()
    }

    fun refreshSheet() = viewModelScope.launch {
        try { _s.update { it.copy(sheet = io { graph.account.googleStatus() }) } } catch (_: Exception) { }
    }

    fun connectSheet(open: (String) -> Unit) = viewModelScope.launch {
        try { open(io { graph.account.googleConnectLink() }) } catch (e: Exception) { _s.update { it.copy(error = e) } }
    }

    fun syncSheet() = viewModelScope.launch {
        try { _s.update { it.copy(sheet = io { graph.account.googleSyncNow() }, message = "Sheet updated.") } }
        catch (e: Exception) { _s.update { it.copy(error = e) } }
    }

    fun disconnectSheet() = viewModelScope.launch {
        try { io { graph.account.googleDisconnect() }; refreshSheet() } catch (e: Exception) { _s.update { it.copy(error = e) } }
    }

    fun checkAssistant() = viewModelScope.launch {
        _s.update { it.copy(checking = true, check = null) }
        try { _s.update { it.copy(check = io { graph.assistant.check() }) } }
        catch (e: Exception) {
            _s.update { it.copy(check = AiCheck("unreachable", "", "Couldn't reach the server: ${e.message ?: "no connection"}. " +
                "If it's been idle it may be waking up; try again in a minute.")) }
        }
        _s.update { it.copy(checking = false) }
    }

    fun set(key: String, value: String) = viewModelScope.launch {
        try { val p = io { graph.account.updatePreferences(mapOf(key to value)) }; _s.update { it.copy(prefs = p, message = "Saved.") }; graph.background.scheduleAll() }
        catch (e: Exception) { _s.update { it.copy(error = e) } }
    }

    fun export(onReady: (String) -> Unit) = viewModelScope.launch {
        try { onReady(io { graph.account.exportData() }) } catch (e: Exception) { _s.update { it.copy(error = e) } }
    }

    fun delete(password: String) = viewModelScope.launch {
        try {
            val notice = io { graph.account.deleteAccount(password) }
            _s.update { it.copy(message = notice ?: "Your account and data were deleted.") }
            graph.onSignedOut()
        } catch (e: Exception) { _s.update { it.copy(error = e) } }
    }

    fun signOut() = viewModelScope.launch { io { graph.auth.logout() }; graph.onSignedOut() }
    fun dismiss() = _s.update { it.copy(error = null, message = null) }
}

private val HHMM = Regex("""^([01]\d|2[0-3]):[0-5]\d$""")

@Composable
fun SettingsScreen(onOpenPaywall: () -> Unit, onConnectCalendar: () -> Unit, calendarConnected: Boolean,
                   onRequestNotifications: () -> Unit, privacyUrl: String) {
    val graph = LocalAppGraph.current
    val vm: SettingsViewModel = viewModel(factory = viewModelFactory { initializer { SettingsViewModel(graph) } })
    val s by vm.state.collectAsStateWithLifecycle()
    val context = LocalContext.current
    // Coming back from the browser after connecting Google Sheets: show the new status.
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { vm.refreshSheet() }
    var editing by remember { mutableStateOf<Pair<String, String>?>(null) }
    var deleting by remember { mutableStateOf(false) }
    var pendingExport by remember { mutableStateOf<String?>(null) }
    val saver = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/json")) { uri ->
        val data = pendingExport
        if (uri != null && data != null) context.contentResolver.openOutputStream(uri)?.use { it.write(data.toByteArray()) }
        pendingExport = null
    }

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        ErrorBanner(s.error, onDismiss = vm::dismiss, onUpgrade = onOpenPaywall)
        s.message?.let { Text(it, Modifier.padding(16.dp, 4.dp), color = MaterialTheme.colorScheme.primary) }

        SectionCard("Plan") {
            val e = s.entitlement
            Text(if (e?.isPro == true) "Pro" + (e.expiresAt?.let { d -> if (e.autoRenewing) " · renews ${d.take(10)}" else " · ends ${d.take(10)}" } ?: "")
                 else "Free")
            s.usage?.let { u ->
                Text("AI messages today: ${u.aiDay.used}/${u.aiDay.limit} · Active tasks: ${u.activeTasks.used}/${u.activeTasks.limit}",
                    style = MaterialTheme.typography.bodySmall)
            }
            TextButton(onClick = onOpenPaywall) { Text(if (e?.isPro == true) "Manage subscription" else "See Pro") }
        }

        SectionCard("Daily routine") {
            listOf("morning_time" to "Wake-up check", "evening_time" to "Evening review", "work_start" to "Work starts",
                "work_end" to "Work ends", "quiet_start" to "Quiet hours start", "quiet_end" to "Quiet hours end").forEach { (k, label) ->
                PrefRow(label, s.prefs[k] ?: "") { editing = k to (s.prefs[k] ?: "") }
            }
            PrefRow("Workdays", s.prefs["workdays"] ?: "") { editing = "workdays" to (s.prefs["workdays"] ?: "") }
            PrefRow("Meeting reminder (min before)", s.prefs["meeting_reminder_minutes"] ?: "") {
                editing = "meeting_reminder_minutes" to (s.prefs["meeting_reminder_minutes"] ?: "") }
        }

        SectionCard("Notifications") {
            listOf("morning_enabled" to "Wake-up check", "evening_enabled" to "Evening review",
                "checkins_every_day" to "Check-ins on weekends too",
                "deadline_reminders" to "Deadline reminders", "overdue_reminders" to "Overdue reminders").forEach { (k, label) ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(label, Modifier.weight(1f))
                    Switch(checked = s.prefs[k] == "true", onCheckedChange = { vm.set(k, it.toString()) })
                }
            }
            TextButton(onClick = onRequestNotifications) { Text("Allow notifications on this phone") }
        }

        SectionCard("Google Sheets log") {
            val sh = s.sheet
            when {
                sh == null -> Text("Checking…")
                !sh.connected && !sh.available -> Text("Not set up on the server yet.")
                !sh.connected -> {
                    Text("Keep a Google Sheet in your Drive with all your tasks and a log of everything you tell " +
                            "the assistant. The app can only see the sheet it creates, nothing else in your Drive.")
                    Button(onClick = { vm.connectSheet { url -> context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) } }) {
                        Text("Connect Google Sheets") }
                }
                else -> {
                    Text("Connected" + (sh.email?.let { " as $it" } ?: "") +
                            (sh.lastSyncedAt?.let { " · updated ${it.take(16).replace('T', ' ')}" } ?: ""))
                    sh.error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                    Row {
                        sh.sheetUrl?.let { url -> TextButton(onClick = {
                            context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) }) { Text("Open sheet") } }
                        TextButton(onClick = { vm.syncSheet() }) { Text("Update now") }
                        TextButton(onClick = { vm.disconnectSheet() }) { Text("Disconnect") }
                    }
                }
            }
        }

        SectionCard("Assistant connection") {
            Text("Not getting answers? Check that the assistant is set up and working.")
            Button(onClick = { vm.checkAssistant() }, enabled = !s.checking) { Text(if (s.checking) "Checking…" else "Check connection") }
            s.check?.let { c ->
                Text(c.message, color = if (c.ok) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error)
            }
        }

        SectionCard("Voice assistant") {
            Text("Make Exec Assistant your phone's assistant to start talking to it with the assistant gesture " +
                    "(long-press the power or home button on most phones). In the screen that opens, choose " +
                    "Digital assistant app, then Exec Assistant. You can also long-press the app icon and tap Talk.")
            TextButton(onClick = { openAssistantSettings(context) }) { Text("Set as phone's assistant") }
        }

        SectionCard("Calendar") {
            Text(if (calendarConnected) "Your phone's calendars are connected (read-only)." else
                "Not connected. Connect to plan around meetings and get meeting reminders.")
            if (!calendarConnected) Button(onClick = onConnectCalendar) { Text("Connect calendar") }
            else TextButton(onClick = { graph.background.syncCalendarNow() }) { Text("Sync now") }
        }

        SectionCard("Privacy & account") {
            TextButton(onClick = { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(privacyUrl))) }) { Text("Privacy policy") }
            TextButton(onClick = { vm.export { json -> pendingExport = json; saver.launch("assistant-data.json") } }) {
                Text("Download my data") }
            TextButton(onClick = { vm.signOut() }) { Text("Sign out") }
            TextButton(onClick = { deleting = true }) { Text("Delete account and data", color = MaterialTheme.colorScheme.error) }
            Text("Version ${graph.appVersion}", style = MaterialTheme.typography.labelSmall)
        }
    }

    editing?.let { (key, current) ->
        var value by remember(key) { mutableStateOf(current) }
        val valid = when (key) {
            "workdays" -> value.split(",").all { it.trim().take(3).lowercase() in listOf("mon", "tue", "wed", "thu", "fri", "sat", "sun") }
            "meeting_reminder_minutes" -> value.toIntOrNull()?.let { it in 0..240 } == true
            else -> HHMM.matches(value.trim())
        }
        AlertDialog(onDismissRequest = { editing = null }, title = { Text("Change") },
            text = { OutlinedTextField(value, { value = it }, isError = !valid, singleLine = true,
                supportingText = { Text(if (key == "workdays") "e.g. Mon,Tue,Wed,Thu,Fri" else if (key.endsWith("minutes")) "0-240" else "24h time, e.g. 07:30") }) },
            confirmButton = { Button(enabled = valid, onClick = { vm.set(key, value.trim()); editing = null }) { Text("Save") } },
            dismissButton = { TextButton(onClick = { editing = null }) { Text("Cancel") } })
    }

    if (deleting) {
        var pw by remember { mutableStateOf("") }
        AlertDialog(onDismissRequest = { deleting = false }, title = { Text("Delete your account?") },
            text = { Column {
                Text("This permanently deletes your account, tasks, plans, chats and calendar data from our servers. " +
                        "It can't be undone. If you have a Google Play subscription, cancel it in Google Play too.")
                OutlinedTextField(pw, { pw = it }, label = { Text("Password") }, visualTransformation = PasswordVisualTransformation(),
                    singleLine = true)
            } },
            confirmButton = { Button(enabled = pw.isNotBlank(), onClick = { vm.delete(pw); deleting = false }) { Text("Delete") } },
            dismissButton = { TextButton(onClick = { deleting = false }) { Text("Cancel") } })
    }
}

@Composable
private fun PrefRow(label: String, value: String, onClick: () -> Unit) {
    Column(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(vertical = 6.dp)) {
        Row { Text(label, Modifier.weight(1f)); Text(value, fontWeight = FontWeight.Medium) }
    }
    HorizontalDivider()
}

/** Android has no in-app prompt for the assistant role, so open the closest settings screen the phone offers. */
private fun openAssistantSettings(context: android.content.Context) {
    val candidates = listOf(android.provider.Settings.ACTION_VOICE_INPUT_SETTINGS,
        android.provider.Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS, android.provider.Settings.ACTION_SETTINGS)
    for (action in candidates) {
        try { context.startActivity(Intent(action).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); return }
        catch (_: android.content.ActivityNotFoundException) { }
    }
}
