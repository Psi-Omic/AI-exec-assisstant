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
        enableEdgeToEdge()
        setContent {
            AppTheme {
                CompositionLocalProvider(LocalAppGraph provides app) {
                    Surface(Modifier.fillMaxSize()) {
                        Box(Modifier.safeDrawingPadding()) {
                            VoiceScreen(onClose = { finish() }, onType = {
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

    companion object { const val ACTION_VOICE = "app.execassist.action.VOICE" }
}
