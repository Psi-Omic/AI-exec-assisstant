package app.execassist.app

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigation.NavGraph.Companion.findStartDestination
import androidx.navigation.NavHostController
import androidx.navigation.NavType
import androidx.navigation.navArgument
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import app.execassist.core.LocalAppGraph
import app.execassist.core.ui.AppTheme
import app.execassist.core.ui.SectionCard
import app.execassist.feature.auth.AuthScreen
import app.execassist.feature.auth.IntroScreen
import app.execassist.feature.calendar.MeetingsScreen
import app.execassist.feature.chat.ChatScreen
import app.execassist.feature.chat.VoiceScreen
import app.execassist.feature.home.HomeScreen
import app.execassist.feature.home.TodaySummary
import app.execassist.feature.settings.SettingsScreen
import app.execassist.feature.subscription.PaywallScreen
import app.execassist.feature.tasks.TaskDetailScreen
import app.execassist.feature.tasks.TasksScreen

class MainActivity : ComponentActivity() {
    private val openRequest = mutableStateOf<String?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        openRequest.value = intent?.getStringExtra(EXTRA_OPEN)
        val app = application as AssistantApplication
        setContent {
            AppTheme {
                CompositionLocalProvider(LocalAppGraph provides app) {
                    Root(openRequest.value) { openRequest.value = null }
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        openRequest.value = intent.getStringExtra(EXTRA_OPEN)
    }

    companion object { const val EXTRA_OPEN = "open" }
}

private data class Tab(val route: String, val label: String)
// Assistant-first: everything starts from the assistant; tasks, meetings and planning open from its summary card.
private val TABS = listOf(Tab("chat", "Assistant"), Tab("settings", "Settings"))
private val TAB_ICONS = mapOf("chat" to "\u2726", "settings" to "\u2699")

@Composable
private fun Root(openRequest: String?, consumed: () -> Unit) {
    val graph = LocalAppGraph.current
    val signedIn by graph.signedIn.collectAsStateWithLifecycle()
    val nav = rememberNavController()
    val context = LocalContext.current
    var calendarGranted by remember { mutableStateOf(graph.deviceCalendar.hasPermission()) }
    var notificationsGranted by remember { mutableStateOf(Build.VERSION.SDK_INT < 33 ||
        context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) }
    val calendarPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        calendarGranted = ok
        if (ok) graph.background.syncCalendarNow()
    }
    val notificationPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        notificationsGranted = ok
    }
    val connectCalendar = { calendarPermission.launch(Manifest.permission.READ_CALENDAR) }
    val askNotifications = {
        if (Build.VERSION.SDK_INT >= 33) notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
    }
    val privacyUrl = BuildConfig.PRIVACY_URL

    if (!signedIn) {
        AuthFlow(privacyUrl)
        return
    }
    LaunchedEffect(openRequest) {
        if (openRequest == "chat") nav.navigate("chat") { launchSingleTop = true }
        if (openRequest == "voice") nav.navigate("voice") { launchSingleTop = true }
        if (openRequest != null) consumed()
    }
    val backStack by nav.currentBackStackEntryAsState()
    val route = backStack?.destination?.route
    Scaffold(bottomBar = {
        if (route != "paywall" && route != "voice") NavigationBar {
            TABS.forEach { t ->
                NavigationBarItem(selected = route?.startsWith(t.route) == true, onClick = { nav.goTab(t.route) },
                    icon = { Text(TAB_ICONS[t.route] ?: "", style = MaterialTheme.typography.titleLarge) },
                    label = { Text(t.label) })
            }
        }
    }) { padding ->
        Box(Modifier.padding(padding)) {
            NavHost(nav, startDestination = "chat?routine={routine}") {
                composable("home") {
                    HomeScreen(
                        onOpenChat = { routine -> nav.navigate(if (routine != null) "chat?routine=$routine" else "chat") },
                        onOpenPaywall = { nav.navigate("paywall") },
                        onOpenTask = { nav.navigate("task/$it") },
                        permissionPrompts = {
                            if (!notificationsGranted) SectionCard("Stay on track") {
                                Text("Allow notifications for your morning check-in, meeting reminders and evening review. " +
                                        "You control which ones in Settings.")
                                Button(onClick = askNotifications) { Text("Allow notifications") }
                            }
                            if (!calendarGranted) SectionCard("Plan around your meetings") {
                                Text("Connect your phone's calendar (read-only) so your plan avoids meetings.")
                                Button(onClick = connectCalendar) { Text("Connect calendar") }
                            }
                        })
                }
                composable("tasks") { TasksScreen(onOpenTask = { nav.navigate("task/$it") }, onOpenPaywall = { nav.navigate("paywall") }) }
                composable("task/{id}") { e ->
                    TaskDetailScreen(e.arguments?.getString("id") ?: "", onBack = { nav.popBackStack() },
                        onOpenPaywall = { nav.navigate("paywall") })
                }
                composable("chat?routine={routine}", arguments = listOf(navArgument("routine") {
                    type = NavType.StringType; nullable = true; defaultValue = null })) { e ->
                    ChatScreen(startRoutine = e.arguments?.getString("routine"), onOpenPaywall = { nav.navigate("paywall") },
                        onOpenVoice = { nav.navigate("voice") },
                        header = {
                            TodaySummary(onTalk = { nav.navigate("voice") }, onOpenTask = { nav.navigate("task/$it") },
                                onOpenTasks = { nav.navigate("tasks") }, onOpenMeetings = { nav.navigate("meetings") },
                                onOpenPlan = { nav.navigate("home") },
                                onBriefing = { evening ->
                                    context.startActivity(Intent(context, VoiceActivity::class.java)
                                        .setAction(VoiceActivity.ACTION_VOICE)
                                        .putExtra(VoiceActivity.EXTRA_BRIEFING,
                                            if (evening) VoiceActivity.EVENING else VoiceActivity.MORNING))
                                }, extra = {
                                    if (!notificationsGranted) SectionCard("Morning wake-up") {
                                        Text("Allow notifications so I can check in when you wake up and remind you " +
                                                "of meetings and deadlines.")
                                        Button(onClick = askNotifications) { Text("Allow notifications") }
                                    }
                                    if (!calendarGranted) SectionCard("Your meetings") {
                                        Text("Connect your phone's calendar (read-only) so I know your meetings.")
                                        Button(onClick = connectCalendar) { Text("Connect calendar") }
                                    }
                                })
                        })
                }
                composable("voice") {
                    VoiceScreen(onClose = { nav.popBackStack() },
                        onType = { nav.navigate("chat") { popUpTo("voice") { inclusive = true }; launchSingleTop = true } })
                }
                composable("meetings") { MeetingsScreen(onOpenPaywall = { nav.navigate("paywall") }, onConnectCalendar = connectCalendar) }
                composable("settings") {
                    SettingsScreen(onOpenPaywall = { nav.navigate("paywall") }, onConnectCalendar = connectCalendar,
                        calendarConnected = calendarGranted, onRequestNotifications = {
                            if (Build.VERSION.SDK_INT >= 33 && !notificationsGranted) askNotifications()
                            else context.startActivity(Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                                .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, context.packageName))
                        }, privacyUrl = privacyUrl)
                }
                composable("paywall") { PaywallScreen(onClose = { nav.popBackStack() }) }
            }
        }
    }
}

private fun NavHostController.goTab(route: String) = navigate(route) {
    popUpTo(graph.findStartDestination().id) { saveState = true }
    launchSingleTop = true
    restoreState = true
}

@Composable
private fun AuthFlow(privacyUrl: String) {
    val nav = rememberNavController()
    val context = LocalContext.current
    val openPrivacy = { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(privacyUrl))) }
    NavHost(nav, startDestination = "intro") {
        composable("intro") { IntroScreen(onCreateAccount = { nav.navigate("register") }, onSignIn = { nav.navigate("login") }) }
        composable("register") { AuthScreen(register = true, onSwitch = { nav.navigate("login") }, onPrivacy = openPrivacy) }
        composable("login") { AuthScreen(register = false, onSwitch = { nav.navigate("register") }, onPrivacy = openPrivacy) }
    }
}
