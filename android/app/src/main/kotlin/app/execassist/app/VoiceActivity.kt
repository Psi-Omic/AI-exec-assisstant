package app.execassist.app

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Surface
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.core.app.NotificationManagerCompat
import app.execassist.app.notifications.Notifier
import app.execassist.core.LocalAppGraph
import app.execassist.core.ui.AppTheme
import app.execassist.feature.chat.VoiceScreen

/**
 * Voice mode on its own, opened by the assistant gesture, the "Talk" app shortcut or another app's assist request.
 * Signed-out users are sent to the main app first.
 */
class VoiceActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val app = application as AssistantApplication
        if (!app.signedIn.value) {
            startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            finish()
            return
        }
        val briefing = intent?.getStringExtra(EXTRA_BRIEFING)
        if (briefing != null) NotificationManagerCompat.from(this).cancel(Notifier.ID_ROUTINE)
        enableEdgeToEdge()
        setContent {
            AppTheme {
                CompositionLocalProvider(LocalAppGraph provides app) {
                    Surface(Modifier.fillMaxSize()) {
                        Box(Modifier.safeDrawingPadding()) {
                            VoiceScreen(briefing = briefing, onClose = { finish() }, onType = {
                                startActivity(Intent(this@VoiceActivity, MainActivity::class.java)
                                    .putExtra(MainActivity.EXTRA_OPEN, "chat")
                                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP))
                                finish()
                            })
                        }
                    }
                }
            }
        }
    }

    /** Opened again while already showing (e.g. "I'm up" tapped): restart with the new request. */
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        recreate()
    }

    companion object {
        const val ACTION_VOICE = "app.execassist.action.VOICE"
        /** Start by reading out a briefing: [MORNING] ("I'm up") or [EVENING] ("Let's review"). */
        const val EXTRA_BRIEFING = "briefing"
        const val MORNING = "morning"
        const val EVENING = "evening"
    }
}
