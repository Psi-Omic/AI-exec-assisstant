package app.execassist.feature.chat

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognitionService
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import java.util.Locale

/**
 * Finds a speech recognizer to use that is NOT this app. When Exec Assistant is the phone's assistant, Android also
 * makes its recognition service the device default; that service forwards to a real recognizer, so both the app and
 * the forwarding service ask for one here and never end up calling themselves.
 */
object Recognizers {
    private const val GOOGLE = "com.google.android.googlequicksearchbox"

    fun external(context: Context): ComponentName? {
        val services = context.packageManager.queryIntentServices(Intent(RecognitionService.SERVICE_INTERFACE), 0)
            .mapNotNull { it.serviceInfo }
            .filter { it.packageName != context.packageName && !it.packageName.startsWith("app.execassist") }
        val pick = services.firstOrNull { it.packageName == GOOGLE } ?: services.firstOrNull() ?: return null
        return ComponentName(pick.packageName, pick.name)
    }

    /** A recognizer object for [external], or the on-device one (Android 12+), or null if the phone has neither. */
    fun create(context: Context): SpeechRecognizer? {
        external(context)?.let { return SpeechRecognizer.createSpeechRecognizer(context, it) }
        if (Build.VERSION.SDK_INT >= 31 && SpeechRecognizer.isOnDeviceRecognitionAvailable(context)) {
            return SpeechRecognizer.createOnDeviceSpeechRecognizer(context)
        }
        return null
    }

    fun available(context: Context): Boolean =
        external(context) != null || (Build.VERSION.SDK_INT >= 31 && SpeechRecognizer.isOnDeviceRecognitionAvailable(context))
}

/**
 * Listening (Android speech recognizer) and speaking (Android text-to-speech) for voice mode.
 * Free, uses the phone's own voice services; the app only ever receives text, never audio.
 * Create, use and release it on the main thread.
 */
class VoiceEngine(context: Context) {
    interface Listener {
        fun onReady() {}
        fun onLevel(level: Float) {}
        fun onPartial(text: String) {}
        fun onFinal(text: String)
        fun onError(code: Int)
    }

    private val ctx = context.applicationContext
    private val main = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private var ttsReady = false
    private var queued: Pair<String, () -> Unit>? = null
    private var onSpoken: (() -> Unit)? = null
    private var utterance = 0

    private val tts: TextToSpeech = TextToSpeech(ctx) { status -> main.post { ttsInit(status) } }

    val canListen: Boolean get() = Recognizers.available(ctx)

    private fun ttsInit(status: Int) {
        ttsReady = status == TextToSpeech.SUCCESS
        if (ttsReady) {
            val want = Locale.getDefault()
            val ok = tts.isLanguageAvailable(want) >= TextToSpeech.LANG_AVAILABLE
            tts.language = if (ok) want else Locale.US
            tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                override fun onStart(utteranceId: String?) {}
                override fun onDone(utteranceId: String?) { main.post { finishedSpeaking(utteranceId) } }
                @Deprecated("Deprecated in Java")
                override fun onError(utteranceId: String?) { main.post { finishedSpeaking(utteranceId) } }
                override fun onError(utteranceId: String?, errorCode: Int) { main.post { finishedSpeaking(utteranceId) } }
                override fun onStop(utteranceId: String?, interrupted: Boolean) { main.post { finishedSpeaking(utteranceId) } }
            })
        }
        queued?.let { (text, done) -> queued = null; speak(text, done) }
    }

    private fun finishedSpeaking(id: String?) {
        if (id != "u$utterance") return
        val done = onSpoken
        onSpoken = null
        done?.invoke()
    }

    fun listen(listener: Listener) {
        cancelListening()
        val r = Recognizers.create(ctx) ?: run { listener.onError(SpeechRecognizer.ERROR_CLIENT); return }
        recognizer = r
        r.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) = listener.onReady()
            override fun onBeginningOfSpeech() {}
            override fun onRmsChanged(rmsdB: Float) = listener.onLevel(((rmsdB + 2f) / 12f).coerceIn(0f, 1f))
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() {}
            override fun onError(error: Int) = listener.onError(error)
            override fun onResults(results: Bundle?) = listener.onFinal(best(results))
            override fun onPartialResults(partialResults: Bundle?) {
                best(partialResults).takeIf { it.isNotBlank() }?.let(listener::onPartial)
            }
            override fun onEvent(eventType: Int, params: Bundle?) {}
        })
        r.startListening(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE, Locale.getDefault().toLanguageTag())
            .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
            .putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, ctx.packageName))
    }

    private fun best(b: Bundle?): String =
        b?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim().orEmpty()

    /** Stop recording and deliver what was heard so far. */
    fun stopListening() { recognizer?.stopListening() }

    fun cancelListening() {
        recognizer?.let { it.cancel(); it.destroy() }
        recognizer = null
    }

    fun speak(text: String, onDone: () -> Unit) {
        val spoken = forSpeech(text)
        if (spoken.isBlank()) { onDone(); return }
        if (!ttsReady) { queued = spoken to onDone; return }
        utterance += 1
        onSpoken = onDone
        tts.speak(spoken, TextToSpeech.QUEUE_FLUSH, null, "u$utterance")
    }

    fun stopSpeaking() {
        queued = null
        onSpoken = null
        if (ttsReady) tts.stop()
    }

    fun release() {
        cancelListening()
        stopSpeaking()
        tts.shutdown()
    }

    companion object {
        /** Assistant replies can contain light formatting; strip what would be read out as symbols. */
        fun forSpeech(text: String): String = text
            .replace(Regex("```[\\s\\S]*?```"), " ")
            .replace(Regex("\\[([^\\]]+)]\\([^)]*\\)"), "$1")
            .replace(Regex("(?m)^\\s*([-*+]|\\d+[.)])\\s+"), "")
            .replace(Regex("[*_`#>|]"), "")
            .replace(Regex("\\s+"), " ")
            .trim()

        /** Phrases that end a spoken conversation instead of being sent to the assistant. */
        fun isGoodbye(text: String): Boolean = text.lowercase(Locale.ROOT).trim().trimEnd('.', '!') in setOf(
            "stop", "that's all", "thats all", "that's it", "thanks that's all", "thank you that's all", "goodbye",
            "bye", "never mind", "nevermind", "cancel", "done", "i'm done", "nothing")
    }
}
