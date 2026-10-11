package app.execassist.data

import app.execassist.domain.*

/** Tolerant JSON-object view: unknown fields are ignored, missing optionals become null. */
@Suppress("UNCHECKED_CAST")
class J(val m: Map<String, Any?>) {
    constructor(any: Any?) : this((any as? Map<String, Any?>) ?: emptyMap())
    fun s(k: String): String? = m[k]?.toString()
    fun str(k: String): String = m[k]?.toString() ?: ""
    fun i(k: String): Int? = (m[k] as? Number)?.toInt()
    fun int(k: String, d: Int = 0): Int = i(k) ?: d
    fun b(k: String): Boolean = m[k] as? Boolean ?: false
    fun obj(k: String): J? = (m[k] as? Map<String, Any?>)?.let { J(it) }
    fun list(k: String): List<J> = (m[k] as? List<*>)?.mapNotNull { (it as? Map<String, Any?>)?.let(::J) } ?: emptyList()
    fun strings(k: String): List<String> = (m[k] as? List<*>)?.mapNotNull { it?.toString() } ?: emptyList()
}

@Suppress("UNCHECKED_CAST")
fun list(any: Any?): List<J> = (any as? List<*>)?.map { J(it) } ?: emptyList()

object Mapper {
    fun user(j: J) = User(j.str("id"), j.str("email"), j.s("display_name"), j.s("timezone") ?: "UTC",
        j.s("morning_time") ?: "08:00", j.s("evening_time") ?: "19:00")

    fun subtask(j: J) = Subtask(j.str("id"), j.str("task_id"), j.str("title"), j.str("status"), j.int("order_index"),
        j.i("estimate_minutes"), j.s("completed_at"))

    fun task(j: J) = TaskItem(
        id = j.str("id"), ref = j.str("ref"), title = j.str("title"), status = j.str("status"), priority = j.str("priority"),
        deadline = j.s("deadline"), plannedDate = j.s("planned_date"), plannedStart = j.s("planned_start"),
        plannedEnd = j.s("planned_end"), percentComplete = j.int("percent_complete"), estimateMinutes = j.i("estimate_minutes"),
        actualMinutes = j.int("actual_minutes"),
        project = j.obj("project")?.let { ProjectRef(it.str("id"), it.str("ref"), it.str("name")) },
        nextAction = j.s("next_action"), blocker = j.s("blocker"), target = j.s("target"),
        subtaskProgress = j.s("subtask_progress") ?: "0/0", description = j.s("description"), notes = j.s("notes"),
        subtasks = j.list("subtasks").map(::subtask))

    fun project(j: J) = Project(j.str("id"), j.str("ref"), j.str("name"), j.s("description"), j.str("status"),
        j.str("priority"), j.s("deadline"))

    fun event(j: J) = CalendarEventItem(j.str("event_id"), j.str("title"), j.str("start"), j.str("end"),
        j.strings("attendees"), j.s("location")?.takeIf { it.isNotBlank() }, j.b("all_day"), j.b("busy"))

    fun block(j: J) = TimeBlockItem(j.str("id"), j.str("task_id"), j.s("task_ref"), j.s("title"), j.str("date"),
        j.str("start"), j.str("end"), j.str("status"))

    fun log(j: J) = DailyLogItem(j.str("id"), j.str("date"), j.str("task_id"), j.s("planned_target"), j.s("actual_result"),
        j.i("effort_minutes"), j.s("status"), j.s("blocker"), j.s("next_action"))

    fun today(j: J): Today {
        val c = j.obj("counts") ?: J(emptyMap<String, Any?>())
        val cal = j.obj("calendar") ?: J(emptyMap<String, Any?>())
        return Today(
            date = j.str("date"), weekday = j.str("weekday"), timezone = j.str("timezone"),
            calendarLastSynced = cal.s("last_synced"), events = cal.list("events").map(::event),
            counts = TodayCounts(c.int("open"), c.int("overdue"), c.int("due_this_week"), c.int("meetings")),
            overdue = j.list("overdue").map(::task), dueSoon = j.list("due_within_7_days").map(::task),
            highPriority = j.list("high_priority").map(::task), inProgress = j.list("in_progress").map(::task),
            blocked = j.list("blocked").map(::task), plannedForDay = j.list("planned_for_day").map(::task),
            timeBlocks = j.list("time_blocks").map(::block), dailyLog = j.list("daily_log").map(::log),
            conflicts = if (j.m["conflicts"] == null) null else j.list("conflicts").map {
                Conflict(it.str("a"), it.str("b"), it.str("from"), it.str("to")) })
    }

    fun plan(j: J) = PlanProposal(
        date = j.str("date"),
        blocks = j.list("blocks").map { ProposedBlock(it.str("task_id"), it.s("task_ref"), it.str("title"), it.str("start"),
            it.str("end"), it.int("minutes"), it.s("target")) },
        unscheduled = j.list("unscheduled").map { Unscheduled(it.s("task_ref"), it.str("title"), it.int("requested_minutes"),
            it.int("scheduled_minutes"), it.str("reason")) },
        notes = j.strings("notes"), freeMinutes = j.int("free_minutes"), capacityMinutes = j.int("capacity_minutes"),
        requestedMinutes = j.int("requested_minutes"), overCapacity = j.b("over_capacity"))

    fun quota(j: J?) = j?.let { Quota(it.int("used"), it.int("limit"), it.int("remaining", it.int("limit") - it.int("used"))) }

    fun chatReply(j: J) = ChatReply(j.str("reply"), j.strings("tools_used"), j.obj("workflow")?.s("mode") ?: "idle",
        j.obj("workflow")?.s("phase"), quota(j.obj("usage")?.obj("day")))

    fun meeting(j: J) = MeetingItem(j.str("id"), j.str("ref"), j.str("title"), j.str("start"), j.str("end"),
        j.strings("attendees"), j.s("location"), j.b("has_brief"))

    fun entitlement(j: J) = Entitlement(j.s("entitlement") ?: "ENTITLEMENT_FREE", j.s("tier") ?: "free", j.s("status"),
        j.s("expires_at"), j.b("auto_renewing"), j.s("product_id"), j.s("base_plan_id"), j.s("needs_attention"),
        j.str("obfuscated_account_id"), j.str("manage_url"))

    @Suppress("UNCHECKED_CAST")
    fun features(j: J) = Features(j.str("tier"),
        (j.m["features"] as? Map<String, Any?>)?.mapValues { it.value == true } ?: emptyMap(),
        (j.m["limits"] as? Map<String, Any?>)?.mapValues { (it.value as? Number)?.toInt() ?: 0 } ?: emptyMap())
}
