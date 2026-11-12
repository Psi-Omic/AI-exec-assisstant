package app.execassist.app.notifications

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import app.execassist.app.AssistantApplication
import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneId

/**
 * Meeting reminders straight from the phone's calendar. They fire even when the phone is offline or the server is
 * asleep. An alarm is set [LEAD_MINUTES] before each meeting in the next 24 hours; the server's own reminder for the
 * same meeting reuses the same notification, so nothing is shown twice.
 */
object MeetingAlarms {
    const val LEAD_MINUTES = 10L
    private const val PREFS = "meeting_alarms"
    private const val KEY_IDS = "ids"
    private const val EXTRA_TITLE = "title"
    private const val EXTRA_START = "start"
    private const val EXTRA_LOCATION = "location"

    data class Upcoming(val title: String, val start: OffsetDateTime, val location: String?)

    fun schedule(context: Context, meetings: List<Upcoming>) {
        val am = context.getSystemService(AlarmManager::class.java) ?: return
        val now = System.currentTimeMillis()
        val ids = mutableSetOf<String>()
        cancelAll(context)
        for (m in meetings) {
            val fireAt = m.start.minusMinutes(LEAD_MINUTES).toInstant().toEpochMilli()
            if (m.start.toInstant().toEpochMilli() <= now) continue
            val id = Notifier.meetingId(m.title, m.start.toString())
            val pi = PendingIntent.getBroadcast(context, id, Intent(context, MeetingAlarmReceiver::class.java)
                .putExtra(EXTRA_TITLE, m.title).putExtra(EXTRA_START, m.start.toString())
                .putExtra(EXTRA_LOCATION, m.location),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
            // Allowed while the phone dozes and needs no special "exact alarm" permission; may be a minute or so late.
            am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, maxOf(fireAt, now + 1_000), pi)
            ids += id.toString()
        }
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putStringSet(KEY_IDS, ids).apply()
    }

    fun cancelAll(context: Context) {
        val am = context.getSystemService(AlarmManager::class.java) ?: return
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        for (id in prefs.getStringSet(KEY_IDS, emptySet()).orEmpty()) {
            val pi = PendingIntent.getBroadcast(context, id.toInt(), Intent(context, MeetingAlarmReceiver::class.java),
                PendingIntent.FLAG_NO_CREATE or PendingIntent.FLAG_IMMUTABLE) ?: continue
            am.cancel(pi)
            pi.cancel()
        }
        prefs.edit().remove(KEY_IDS).apply()
    }

    internal fun fire(context: Context, intent: Intent) {
        val title = intent.getStringExtra(EXTRA_TITLE) ?: return
        val startIso = intent.getStringExtra(EXTRA_START) ?: return
        val start = runCatching { OffsetDateTime.parse(startIso) }.getOrNull() ?: return
        val mins = maxOf(0L, (start.toInstant().toEpochMilli() - System.currentTimeMillis()) / 60_000)
        val local = start.atZoneSameInstant(ZoneId.systemDefault())
        val where = intent.getStringExtra(EXTRA_LOCATION)?.takeIf { it.isNotBlank() }?.let { " · $it" } ?: ""
        val heading = if (mins <= 1) "Meeting starting now" else "Meeting in $mins min"
        Notifier.show(context, Notifier.meetingId(title, startIso), Notifier.CH_MEETING, heading,
            "$title at %02d:%02d$where".format(local.hour, local.minute), withReply = false, openChat = false)
    }
}

class MeetingAlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) = MeetingAlarms.fire(context, intent)
}

/** Reads the next 24 hours of the phone calendar (no network needed) and (re)sets the meeting alarms. */
class MeetingAlarmWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val app = applicationContext as AssistantApplication
        if (!app.signedIn.value || !app.deviceCalendar.hasPermission()) {
            MeetingAlarms.cancelAll(applicationContext)
            return Result.success()
        }
        val now = System.currentTimeMillis()
        val events = runCatching { app.deviceCalendar.readWindow(now, now + 24 * 3600_000L) }.getOrDefault(emptyList())
        val upcoming = events.filter { !it.allDay && it.busy }.mapNotNull { e ->
            runCatching { MeetingAlarms.Upcoming(e.title, OffsetDateTime.parse(e.start), e.location) }.getOrNull()
        }.filter { it.start.toInstant().isAfter(Instant.ofEpochMilli(now)) }
        MeetingAlarms.schedule(applicationContext, upcoming)
        return Result.success()
    }
}
