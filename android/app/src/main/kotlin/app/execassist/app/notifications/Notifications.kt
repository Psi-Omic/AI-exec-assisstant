package app.execassist.app.notifications

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.RemoteInput
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import app.execassist.app.AssistantApplication
import app.execassist.app.MainActivity
import app.execassist.app.R
import app.execassist.core.BackgroundWork
import app.execassist.domain.AppNotification
import app.execassist.domain.SyncCalendarUseCase
import java.time.Duration
import java.time.OffsetDateTime
import java.time.ZoneId
import java.util.concurrent.TimeUnit

object Notifier {
    const val CH_ROUTINE = "routines"
    const val CH_MEETING = "meetings"
    const val CH_REMINDER = "reminders"
    const val KEY_REPLY = "reply"
    const val EXTRA_NOTIFICATION_ID = "nid"
    private const val ID_ROUTINE = 1

    fun createChannels(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CH_ROUTINE, "Morning & evening check-ins", NotificationManager.IMPORTANCE_HIGH))
        nm.createNotificationChannel(NotificationChannel(CH_MEETING, "Meeting reminders", NotificationManager.IMPORTANCE_HIGH))
        nm.createNotificationChannel(NotificationChannel(CH_REMINDER, "Deadlines & reminders", NotificationManager.IMPORTANCE_DEFAULT))
    }

    private fun allowed(context: Context) = Build.VERSION.SDK_INT < 33 ||
        context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    fun post(context: Context, n: AppNotification) {
        val channel = when (n.kind) { "morning", "evening" -> CH_ROUTINE; "meeting" -> CH_MEETING; else -> CH_REMINDER }
        val id = if (n.kind == "morning" || n.kind == "evening") ID_ROUTINE else (n.key.hashCode() and 0x0fffffff) + 100
        show(context, id, channel, n.title, n.body, n.replyEnabled, openChat = n.replyEnabled)
    }

    fun show(context: Context, id: Int, channel: String, title: String, body: String, withReply: Boolean, openChat: Boolean) {
        if (!allowed(context)) return
        val open = PendingIntent.getActivity(context, id, Intent(context, MainActivity::class.java)
            .putExtra(MainActivity.EXTRA_OPEN, if (openChat) "chat" else "home")
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val b = NotificationCompat.Builder(context, channel)
            .setSmallIcon(R.drawable.ic_stat_assistant)
            .setContentTitle(title)
            .setContentText(body.lineSequence().firstOrNull() ?: body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setContentIntent(open)
            .setAutoCancel(!withReply)
        if (withReply) {
            val input = RemoteInput.Builder(KEY_REPLY).setLabel("Reply to your assistant").build()
            val flags = PendingIntent.FLAG_UPDATE_CURRENT or (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
            val reply = PendingIntent.getBroadcast(context, id, Intent(context, ReplyReceiver::class.java)
                .putExtra(EXTRA_NOTIFICATION_ID, id), flags)
            b.addAction(NotificationCompat.Action.Builder(R.drawable.ic_stat_assistant, "Reply", reply).addRemoteInput(input).build())
        }
        try { NotificationManagerCompat.from(context).notify(id, b.build()) } catch (_: SecurityException) { }
    }
}

/** Polls the backend for due notifications. The server decides what is due (quiet hours, dedup, no nagging). */
class PollWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val app = applicationContext as AssistantApplication
        if (!app.signedIn.value) return Result.success()
        return try {
            val pending = app.notifications.pending()
            pending.notifications.forEach { Notifier.post(applicationContext, it) }
            WorkScheduler(applicationContext).scheduleNextCheck(pending.nextCheckAt)
            Result.success()
        } catch (e: Exception) {
            Result.retry()
        }
    }
}

/** Uploads the next 14 days of the phone calendar so plans avoid meetings. */
class CalendarSyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val app = applicationContext as AssistantApplication
        if (!app.signedIn.value || !app.deviceCalendar.hasPermission()) return Result.success()
        return try {
            val zone = ZoneId.systemDefault()
            val start = java.time.LocalDate.now(zone).atStartOfDay(zone)
            val end = start.plusDays(14)
            val events = app.deviceCalendar.readWindow(start.toInstant().toEpochMilli(), end.toInstant().toEpochMilli())
            SyncCalendarUseCase(app.calendar)(start.toOffsetDateTime().toString(), end.toOffsetDateTime().toString(), events)
            Result.success()
        } catch (e: Exception) {
            Result.retry()
        }
    }
}

/** Sends a reply typed into a check-in notification to the assistant, then shows the answer. */
class ReplyWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val app = applicationContext as AssistantApplication
        val text = inputData.getString("text") ?: return Result.success()
        val id = inputData.getInt("nid", 1)
        return try {
            val reply = app.assistant.send(text)
            Notifier.show(applicationContext, id, Notifier.CH_ROUTINE, "Assistant", reply.reply, withReply = true, openChat = true)
            Result.success()
        } catch (e: Exception) {
            Notifier.show(applicationContext, id, Notifier.CH_ROUTINE, "Assistant",
                "Couldn't send that - open the app to continue. (${e.message})", withReply = false, openChat = true)
            Result.success()
        }
    }
}

class ReplyReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val text = RemoteInput.getResultsFromIntent(intent)?.getCharSequence(Notifier.KEY_REPLY)?.toString() ?: return
        val id = intent.getIntExtra(Notifier.EXTRA_NOTIFICATION_ID, 1)
        Notifier.show(context, id, Notifier.CH_ROUTINE, "You", text, withReply = false, openChat = true)
        WorkManager.getInstance(context).enqueue(OneTimeWorkRequestBuilder<ReplyWorker>()
            .setInputData(workDataOf("text" to text, "nid" to id))
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .build())
    }
}

class WorkScheduler(private val context: Context) : BackgroundWork {
    private val wm get() = WorkManager.getInstance(context)
    private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

    override fun scheduleAll() {
        wm.enqueueUniquePeriodicWork("poll", ExistingPeriodicWorkPolicy.KEEP,
            PeriodicWorkRequestBuilder<PollWorker>(15, TimeUnit.MINUTES).setConstraints(online).build())
        wm.enqueueUniquePeriodicWork("calendar", ExistingPeriodicWorkPolicy.KEEP,
            PeriodicWorkRequestBuilder<CalendarSyncWorker>(3, TimeUnit.HOURS).setConstraints(online).build())
        wm.enqueueUniqueWork("poll-now", ExistingWorkPolicy.REPLACE,
            OneTimeWorkRequestBuilder<PollWorker>().setConstraints(online).build())
        syncCalendarNow()
    }

    /** One-shot poll at the moment the server says something may be due (morning time, meeting lead time, ...). */
    fun scheduleNextCheck(iso: String) {
        val delay = runCatching { Duration.between(OffsetDateTime.now(), OffsetDateTime.parse(iso)) }.getOrNull() ?: return
        if (delay.isNegative) return
        wm.enqueueUniqueWork("poll-next", ExistingWorkPolicy.REPLACE, OneTimeWorkRequestBuilder<PollWorker>()
            .setInitialDelay(delay.toMillis() + 5_000, TimeUnit.MILLISECONDS).setConstraints(online).build())
    }

    override fun syncCalendarNow() {
        wm.enqueueUniqueWork("calendar-now", ExistingWorkPolicy.REPLACE,
            OneTimeWorkRequestBuilder<CalendarSyncWorker>().setConstraints(online).build())
    }

    override fun cancelAll() {
        listOf("poll", "calendar", "poll-now", "poll-next", "calendar-now").forEach { wm.cancelUniqueWork(it) }
    }
}
