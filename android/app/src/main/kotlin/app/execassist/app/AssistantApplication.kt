package app.execassist.app

import android.app.Application
import android.content.Intent
import android.content.pm.ShortcutInfo
import android.content.pm.ShortcutManager
import android.graphics.drawable.Icon
import android.os.Build
import app.execassist.app.notifications.Notifier
import app.execassist.app.notifications.WorkScheduler
import app.execassist.core.AppGraph
import app.execassist.core.BackgroundWork
import app.execassist.core.BillingGateway
import app.execassist.core.DeviceCalendar
import app.execassist.data.DataGraph
import app.execassist.feature.calendar.DeviceCalendarReader
import app.execassist.feature.subscription.PlayBillingManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

class AssistantApplication : Application(), AppGraph {
    val appScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val _signedIn = MutableStateFlow(false)
    override val signedIn: StateFlow<Boolean> = _signedIn

    private lateinit var data: DataGraph
    override val auth get() = data.auth
    override val tasks get() = data.tasks
    override val planning get() = data.planning
    override val assistant get() = data.assistant
    override val calendar get() = data.calendar
    override val subscriptions get() = data.subscriptions
    override val account get() = data.account
    override val notifications get() = data.notifications
    override lateinit var deviceCalendar: DeviceCalendar
    override lateinit var billing: BillingGateway
    override lateinit var background: BackgroundWork
    override val appVersion: String get() = BuildConfig.VERSION_NAME

    override fun onCreate() {
        super.onCreate()
        val tokens = KeystoreTokenStore(this)
        data = DataGraph(BuildConfig.API_BASE_URL, tokens, "${Build.MANUFACTURER} ${Build.MODEL}".take(100),
            onSignedOut = { _signedIn.value = false })
        deviceCalendar = DeviceCalendarReader(this)
        billing = PlayBillingManager(this, data.subscriptions, appScope)
        background = WorkScheduler(this)
        Notifier.createChannels(this)
        addTalkShortcut()
        _signedIn.value = data.auth.isSignedIn()
        if (_signedIn.value) background.scheduleAll()
    }

    /** Long-press the app icon (or drag the shortcut to the home screen) to jump straight into voice mode. */
    private fun addTalkShortcut() {
        val sm = getSystemService(ShortcutManager::class.java) ?: return
        val talk = ShortcutInfo.Builder(this, "talk")
            .setShortLabel("Talk")
            .setLongLabel("Talk to your assistant")
            .setIcon(Icon.createWithResource(this, R.mipmap.ic_launcher))
            .setIntent(Intent(this, VoiceActivity::class.java).setAction(VoiceActivity.ACTION_VOICE))
            .build()
        runCatching { sm.dynamicShortcuts = listOf(talk) }
    }

    override fun onSignedIn() {
        _signedIn.value = true
        background.scheduleAll()
    }

    override fun onSignedOut() {
        background.cancelAll()
        data.tokens.clear()
        _signedIn.value = false
    }
}
