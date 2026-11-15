package app.execassist.app.notifications

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import java.time.LocalDate
import java.time.OffsetDateTime

/**
 * Morning and evening check-ins straight from the phone. The server tells the phone the exact time of the next
 * check-ins (it knows the user's settings, quiet hours and days); the phone sets an alarm for each, so the check-in
 * appears on time even when background work is delayed or the server is asleep. The server's own copy of the same
 * check-in is skipped if the alarm already showed it.
 */
object RoutineAlarms {
    private const val PREFS = "routine_alarms"
    private const val EXTRA_KIND = "kind"
    private const val REQ_MORNING = 0x7e01
    private const val REQ_EVENING = 0x7e02

    fun schedule(context: Context, morningAt: String?, eveningAt: String?) {
        set(context, "morning", REQ_MORNING, morningAt)
        set(context, "evening", REQ_EVENING, eveningAt)
    }

    private fun set(context: Context, kind: String, req: Int, iso: String?) {
        val am = context.getSystemService(AlarmManager::class.java) ?: return
        val intent = Intent(context, RoutineAlarmReceiver::class.java).putExtra(EXTRA_KIND, kind)
        val at = iso?.let { runCatching { OffsetDateTime.parse(it).toInstant().toEpochMilli() }.getOrNull() }
        if (at == null || at <= System.currentTimeMillis()) {
            PendingIntent.getBroadcast(context, req, intent, PendingIntent.FLAG_NO_CREATE or PendingIntent.FLAG_IMMUTABLE)
                ?.let { am.cancel(it); it.cancel() }
            return
        }
        val pi = PendingIntent.getBroadcast(context, req, intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        // Fires while the phone dozes and needs no special permission; can be a few minutes late on some phones.
        am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi)
    }

    fun cancelAll(context: Context) = schedule(context, null, null)

    fun alreadyShown(context: Context, kind: String): Boolean =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(kind, null) == LocalDate.now().toString()

    fun markShown(context: Context, kind: String) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(kind, LocalDate.now().toString()).apply()
    }

    internal fun fire(context: Context, kind: String) {
        if (alreadyShown(context, kind)) return
        markShown(context, kind)
        if (kind == "morning")
            Notifier.wake(context, "Good morning! Are you up?",
                "Tap I'm up and I'll talk you through today's tasks and meetings.", snoozes = 0)
        else
            Notifier.evening(context, "How did today go?",
                "Tap Let's review and I'll recap what you finished and what's left for tomorrow.", snoozes = 0)
        // Ask the server for anything else due, and for the next check-in times.
        WorkScheduler(context).pollNow()
    }
}

class RoutineAlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        RoutineAlarms.fire(context, intent.getStringExtra("kind") ?: return)
    }
}
