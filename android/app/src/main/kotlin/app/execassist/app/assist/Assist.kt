package app.execassist.app.assist

import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.RemoteException
import android.service.voice.VoiceInteractionService
import android.service.voice.VoiceInteractionSession
import android.service.voice.VoiceInteractionSessionService
import android.speech.RecognitionListener
import android.speech.RecognitionService
import android.speech.SpeechRecognizer
import app.execassist.app.VoiceActivity
import app.execassist.feature.chat.Recognizers

/**
 * Lets the user pick Exec Assistant as the phone's digital assistant (Settings > Apps > Default apps >
 * Digital assistant app). Android then opens it on the assistant gesture: long-press the power or home button,
 * or swipe up from a bottom corner, depending on the phone.
 *
 * Android only lists apps that declare all three services below; this class itself needs no logic.
 */
class AssistService : VoiceInteractionService()

class AssistSessionService : VoiceInteractionSessionService() {
    override fun onNewSession(args: Bundle?): VoiceInteractionSession = AssistSession(this)
}

/** The assistant gesture opens voice mode in its own window, then this (invisible) session steps aside. */
class AssistSession(context: Context) : VoiceInteractionSession(context) {
    override fun onShow(args: Bundle?, showFlags: Int) {
        super.onShow(args, showFlags)
        val intent = Intent(context, VoiceActivity::class.java).setAction(VoiceActivity.ACTION_VOICE)
        if (Build.VERSION.SDK_INT >= 29) startAssistantActivity(intent)
        else context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        hide()
    }
}

/**
 * Required by Android for an assistant app. Choosing an assistant also makes its recognizer the phone's default,
 * so instead of a stub (which would break voice typing in other apps) this forwards every request to the phone's
 * real recognizer (usually Google's).
 */
class ForwardingRecognitionService : RecognitionService() {
    private var delegate: SpeechRecognizer? = null

    override fun onStartListening(recognizerIntent: Intent, listener: Callback) {
        delegate?.destroy()
        val d = Recognizers.create(this) ?: run { safe { listener.error(SpeechRecognizer.ERROR_CLIENT) }; return }
        delegate = d
        d.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) = safe { listener.readyForSpeech(params ?: Bundle()) }
            override fun onBeginningOfSpeech() = safe { listener.beginningOfSpeech() }
            override fun onRmsChanged(rmsdB: Float) = safe { listener.rmsChanged(rmsdB) }
            override fun onBufferReceived(buffer: ByteArray?) = safe { if (buffer != null) listener.bufferReceived(buffer) }
            override fun onEndOfSpeech() = safe { listener.endOfSpeech() }
            override fun onError(error: Int) = safe { listener.error(error) }
            override fun onResults(results: Bundle?) = safe { listener.results(results ?: Bundle()) }
            override fun onPartialResults(partialResults: Bundle?) = safe { listener.partialResults(partialResults ?: Bundle()) }
            override fun onEvent(eventType: Int, params: Bundle?) {}
        })
        d.startListening(recognizerIntent)
    }

    override fun onStopListening(listener: Callback) { delegate?.stopListening() }

    override fun onCancel(listener: Callback) { delegate?.cancel() }

    override fun onDestroy() {
        delegate?.destroy()
        delegate = null
        super.onDestroy()
    }

    private inline fun safe(block: () -> Unit) {
        try { block() } catch (_: RemoteException) { /* the caller went away */ }
    }
}
