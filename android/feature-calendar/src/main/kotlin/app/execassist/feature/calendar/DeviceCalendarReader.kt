package app.execassist.feature.calendar

import android.Manifest
import android.content.ContentUris
import android.content.Context
import android.content.pm.PackageManager
import android.provider.CalendarContract
import app.execassist.core.DeviceCalendar
import app.execassist.domain.DeviceEvent
import java.time.Instant
import java.time.ZoneId
import java.time.ZoneOffset

/**
 * First calendar provider: the calendars already synced on the phone (Google, Outlook/Exchange, Samsung...),
 * read with CalendarContract. Read-only. Declined events and hidden calendars are skipped; "free" events are
 * uploaded as non-busy so they don't block planning.
 */
class DeviceCalendarReader(private val context: Context) : DeviceCalendar {
    override fun hasPermission(): Boolean =
        context.checkSelfPermission(Manifest.permission.READ_CALENDAR) == PackageManager.PERMISSION_GRANTED

    override fun readWindow(startMillis: Long, endMillis: Long): List<DeviceEvent> {
        if (!hasPermission()) return emptyList()
        val zone = ZoneId.systemDefault()
        val uri = CalendarContract.Instances.CONTENT_URI.buildUpon().also {
            ContentUris.appendId(it, startMillis)
            ContentUris.appendId(it, endMillis)
        }.build()
        val projection = arrayOf(
            CalendarContract.Instances.EVENT_ID, CalendarContract.Instances.BEGIN, CalendarContract.Instances.END,
            CalendarContract.Instances.TITLE, CalendarContract.Instances.EVENT_LOCATION, CalendarContract.Instances.DESCRIPTION,
            CalendarContract.Instances.ALL_DAY, CalendarContract.Instances.AVAILABILITY,
            CalendarContract.Instances.SELF_ATTENDEE_STATUS, CalendarContract.Instances.VISIBLE,
            CalendarContract.Instances.OWNER_ACCOUNT)
        val out = ArrayList<DeviceEvent>()
        context.contentResolver.query(uri, projection, null, null, CalendarContract.Instances.BEGIN + " ASC")?.use { c ->
            while (c.moveToNext() && out.size < 1000) {
                if (c.getInt(9) == 0) continue
                if (c.getInt(8) == CalendarContract.Attendees.ATTENDEE_STATUS_DECLINED) continue
                val eventId = c.getLong(0)
                val begin = c.getLong(1)
                val end = c.getLong(2)
                val allDay = c.getInt(6) == 1
                val (s, e) = if (allDay) {
                    // all-day instances are stored as UTC midnights
                    Instant.ofEpochMilli(begin).atZone(ZoneOffset.UTC).toLocalDate().atStartOfDay(zone) to
                        Instant.ofEpochMilli(end).atZone(ZoneOffset.UTC).toLocalDate().atStartOfDay(zone)
                } else Instant.ofEpochMilli(begin).atZone(zone) to Instant.ofEpochMilli(end).atZone(zone)
                out.add(DeviceEvent(
                    eventId = "$eventId@$begin", title = c.getString(3) ?: "(untitled)",
                    start = s.toOffsetDateTime().toString(), end = e.toOffsetDateTime().toString(), allDay = allDay,
                    busy = c.getInt(7) != CalendarContract.Events.AVAILABILITY_FREE, location = c.getString(4),
                    attendees = attendees(eventId, c.getString(10)), description = c.getString(5)?.take(2000)))
            }
        }
        return out
    }

    private fun attendees(eventId: Long, self: String?): List<String> {
        val list = ArrayList<String>()
        runCatching {
            context.contentResolver.query(CalendarContract.Attendees.CONTENT_URI,
                arrayOf(CalendarContract.Attendees.ATTENDEE_EMAIL, CalendarContract.Attendees.ATTENDEE_NAME),
                CalendarContract.Attendees.EVENT_ID + "=?", arrayOf(eventId.toString()), null)?.use { c ->
                while (c.moveToNext() && list.size < 30) {
                    val email = c.getString(0)
                    if (email != null && self != null && email.equals(self, ignoreCase = true)) continue
                    (email?.takeIf { it.isNotBlank() } ?: c.getString(1))?.takeIf { it.isNotBlank() }?.let(list::add)
                }
            }
        }
        return list
    }
}
