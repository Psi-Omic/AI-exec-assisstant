package app.execassist.data

import app.execassist.data.json.Json
import app.execassist.domain.*

class AuthRepositoryImpl(private val api: ApiClient, private val tokens: TokenStore, private val device: String?) : AuthRepository {
    override fun isSignedIn() = tokens.refreshToken != null

    private fun session(resp: Any?): User {
        val j = J(resp)
        tokens.save(j.str("access_token"), j.str("refresh_token"))
        return Mapper.user(j.obj("user")!!)
    }

    override fun register(email: String, password: String, displayName: String?, timezone: String): User =
        session(api.post("/auth/register", mapOf("email" to email.trim(), "password" to password,
            "display_name" to displayName, "timezone" to timezone, "device" to device), auth = false))

    override fun login(email: String, password: String): User =
        session(api.post("/auth/login", mapOf("email" to email.trim(), "password" to password, "device" to device), auth = false))

    override fun logout() {
        tokens.refreshToken?.let { rt -> runCatching { api.post("/auth/logout", mapOf("refresh_token" to rt), auth = false) } }
        tokens.clear()
    }

    override fun me(): User = Mapper.user(J(api.get("/me")))
}

class TaskRepositoryImpl(private val api: ApiClient) : TaskRepository {
    override fun list(query: String?, includeClosed: Boolean, projectId: String?): List<TaskItem> =
        list(api.get("/tasks", mapOf("q" to query?.takeIf { it.isNotBlank() }, "include_closed" to includeClosed,
            "project_id" to projectId))).map(Mapper::task)

    override fun get(id: String) = Mapper.task(J(api.get("/tasks/$id")))

    override fun create(task: NewTask): TaskItem = Mapper.task(J(api.post("/tasks", linkedMapOf(
        "title" to task.title, "project_id" to task.projectId, "description" to task.description, "priority" to task.priority,
        "deadline" to task.deadline, "estimate_minutes" to task.estimateMinutes,
        "subtasks" to task.subtasks.takeIf { it.isNotEmpty() }, "force" to task.force).filterValues { it != null },
        idempotencyKey = api.newIdempotencyKey())))

    override fun update(id: String, changes: Map<String, Any?>) = Mapper.task(J(api.patch("/tasks/$id", changes)))
    override fun delete(id: String) { api.delete("/tasks/$id") }
    override fun addSubtask(taskId: String, title: String) = Mapper.subtask(J(api.post("/tasks/$taskId/subtasks", mapOf("title" to title))))
    override fun setSubtaskStatus(subtaskId: String, status: String) =
        Mapper.subtask(J(api.patch("/subtasks/$subtaskId", mapOf("status" to status))))
    override fun projects(includeClosed: Boolean) = list(api.get("/projects", mapOf("include_closed" to includeClosed))).map(Mapper::project)
    override fun createProject(name: String, deadline: String?) =
        Mapper.project(J(api.post("/projects", mapOf("name" to name, "deadline" to deadline).filterValues { it != null },
            idempotencyKey = api.newIdempotencyKey())))
}

class PlanningRepositoryImpl(private val api: ApiClient) : PlanningRepository {
    override fun today(date: String?) = Mapper.today(J(api.get("/today", mapOf("date" to date))))

    override fun propose(selections: List<PlanSelection>, date: String?) = Mapper.plan(J(api.post("/today/plan", mapOf(
        "date" to date, "selections" to selections.map {
            mapOf("task" to it.task, "minutes" to it.minutes, "target" to it.target).filterValues { v -> v != null } }
    ).filterValues { it != null })))

    override fun confirm(plan: PlanProposal): Int = J(api.post("/today/plan/confirm", mapOf("date" to plan.date,
        "blocks" to plan.blocks.map { mapOf("task_id" to it.taskId, "start" to it.start, "end" to it.end,
            "minutes" to it.minutes, "target" to it.target) }), idempotencyKey = api.newIdempotencyKey())).int("blocks_created")

    override fun review(entries: List<ReviewEntry>, date: String?): ReviewResult {
        val j = J(api.post("/daily-review", mapOf("date" to date, "entries" to entries.map {
            mapOf("task" to it.task, "outcome" to it.outcome.wire, "percent_complete" to it.percentComplete,
                "effort_minutes" to it.effortMinutes, "actual_result" to it.actualResult, "blocker" to it.blocker,
                "next_action" to it.nextAction).filterValues { v -> v != null } }).filterValues { it != null },
            idempotencyKey = api.newIdempotencyKey()))
        return ReviewResult(j.list("tasks").map(Mapper::task), (j.obj("reschedule_proposal")?.list("items") ?: emptyList()).map {
            RescheduleSuggestion(it.str("task"), it.str("title"), it.int("percent_complete"), it.i("remaining_minutes_estimate"),
                it.str("suggested_date"), it.s("deadline"), it.s("warning")) })
    }

    override fun reschedule(tasks: List<String>, newDate: String, fromDate: String?) {
        api.post("/daily-review/reschedule", mapOf("tasks" to tasks, "new_date" to newDate, "from_date" to fromDate)
            .filterValues { it != null })
    }
}

class AssistantRepositoryImpl(private val api: ApiClient) : AssistantRepository {
    override fun send(message: String, voice: Boolean) = Mapper.chatReply(J(api.post("/ai/chat",
        if (voice) mapOf("message" to message, "voice" to true) else mapOf("message" to message),
        idempotencyKey = api.newIdempotencyKey())))
    override fun history(limit: Int) = list(api.get("/ai/messages", mapOf("limit" to limit))).map {
        ChatMessage((it.m["id"] as Number).toLong(), it.str("role"), it.str("content"), it.str("created_at")) }
    override fun startMorning() = Mapper.chatReply(J(api.post("/ai/morning-plan")))
    override fun startEvening() = Mapper.chatReply(J(api.post("/ai/evening-review")))
    override fun briefing() = Mapper.chatReply(J(api.post("/ai/briefing")))
    override fun eveningBriefing() = Mapper.chatReply(J(api.post("/ai/evening-briefing")))
    override fun check(): AiCheck = J(api.get("/ai/check")).let { AiCheck(it.str("ai"), it.str("model"), it.str("message")) }
    override fun report(messageId: Long?, excerpt: String, reason: String) {
        api.post("/ai/report", mapOf("reason" to reason, "excerpt" to excerpt.take(1000),
            "message_id" to messageId?.takeIf { it > 0 }).filterValues { it != null })
    }
}

class CalendarRepositoryImpl(private val api: ApiClient) : CalendarRepository {
    override fun sync(windowStart: String, windowEnd: String, events: List<DeviceEvent>): Int =
        J(api.post("/calendar/sync", mapOf("window_start" to windowStart, "window_end" to windowEnd, "events" to events.map {
            mapOf("event_id" to it.eventId, "title" to it.title, "start" to it.start, "end" to it.end, "all_day" to it.allDay,
                "busy" to it.busy, "location" to it.location, "attendees" to it.attendees,
                "description" to it.description?.take(4000)) }))).int("events")

    override fun upcomingMeetings(hours: Int) = list(api.get("/meetings/upcoming", mapOf("hours" to hours))).map(Mapper::meeting)

    override fun brief(meetingId: String): MeetingBrief {
        val j = J(api.get("/meetings/$meetingId/brief"))
        return MeetingBrief(Mapper.meeting(j.obj("meeting")!!), j.str("brief"), j.b("found_context"),
            j.obj("suggestions")?.strings("preparation") ?: emptyList())
    }

    override fun addNotes(meetingId: String, notes: String) { api.post("/meetings/$meetingId/notes", mapOf("notes" to notes)) }
}

class SubscriptionRepositoryImpl(private val api: ApiClient) : SubscriptionRepository {
    override fun status() = Mapper.entitlement(J(api.get("/subscription")))
    override fun verify(purchaseToken: String, productId: String) = Mapper.entitlement(J(api.post("/subscription/google/verify",
        mapOf("purchase_token" to purchaseToken, "product_id" to productId))))
    override fun sync(purchases: List<Pair<String, String>>) = Mapper.entitlement(J(api.post("/subscription/sync",
        mapOf("purchases" to purchases.map { mapOf("purchase_token" to it.first, "product_id" to it.second) }))))
    override fun features() = Mapper.features(J(api.get("/features")))
    override fun usage(): UsageSummary {
        val j = J(api.get("/usage"))
        val ai = j.obj("ai_messages")
        return UsageSummary(j.str("tier"), Mapper.quota(ai?.obj("day"))!!, Mapper.quota(ai?.obj("month"))!!,
            Mapper.quota(j.obj("active_tasks"))!!, Mapper.quota(j.obj("active_projects"))!!)
    }
    override fun plans(): PlansInfo {
        val j = J(api.get("/plans"))
        val p = j.obj("paywall")!!
        return PlansInfo(j.list("products").map { ProductConfig(it.str("product_id"), it.strings("base_plans")) },
            PaywallText(p.str("title"), p.strings("benefits"), p.str("footnote"), p.str("renewal_terms"), p.str("terms_url"),
                p.str("privacy_url")))
    }
    override fun event(name: String) { runCatching { api.post("/analytics/$name") } }
}

class AccountRepositoryImpl(private val api: ApiClient, private val tokens: TokenStore) : AccountRepository {
    @Suppress("UNCHECKED_CAST")
    override fun preferences(): Map<String, String> =
        ((J(api.get("/me")).m["preferences"] as? Map<String, Any?>) ?: emptyMap()).mapValues { it.value.toString() }

    override fun updatePreferences(values: Map<String, String>): Map<String, String> {
        val top = setOf("timezone", "morning_time", "evening_time")
        val notif = setOf("quiet_start", "quiet_end", "morning_enabled", "evening_enabled", "meeting_reminder_minutes",
            "deadline_reminders", "overdue_reminders", "checkins_every_day")
        val body = LinkedHashMap<String, Any?>()
        values.filterKeys { it in top }.forEach { (k, v) -> body[k] = v }
        values.filterKeys { it in notif }.takeIf { it.isNotEmpty() }?.let { body["notification_preferences"] = it }
        values.filterKeys { it !in top && it !in notif }.takeIf { it.isNotEmpty() }?.let { body["planning_preferences"] = it }
        api.patch("/me", body)
        return preferences()
    }

    override fun exportData(): String = Json.stringify(api.get("/me/export"))

    private fun sheet(j: J) = GoogleSheetStatus(j.b("connected"), j.b("available") || j.b("connected"), j.s("email"),
        j.s("sheet_url"), j.s("last_synced_at"), j.s("error"))
    override fun googleStatus() = sheet(J(api.get("/google/status")))
    override fun googleConnectLink(): String = J(api.post("/google/connect-link")).str("url")
    override fun googleSyncNow() = sheet(J(api.post("/google/sync")))
    override fun googleDisconnect() { api.delete("/google") }

    override fun deleteAccount(password: String): String? {
        val j = J(api.delete("/me", mapOf("password" to password, "confirm" to true)))
        tokens.clear()
        return j.s("subscription_notice")
    }
}

class NotificationRepositoryImpl(private val api: ApiClient) : NotificationRepository {
    override fun pending(): PendingNotifications {
        val j = J(api.get("/notifications/pending"))
        return PendingNotifications(j.list("notifications").map {
            AppNotification(it.str("kind"), it.str("key"), it.str("title"), it.str("body"), it.b("reply_enabled"),
                it.s("at"), it.s("subject")) },
            j.str("next_check_at"), j.obj("routines")?.s("morning"), j.obj("routines")?.s("evening"))
    }
}

/** Everything the UI needs, built once per process. */
class DataGraph(baseUrl: String, val tokens: TokenStore, device: String?, transport: HttpTransport = UrlConnectionTransport(),
                onSignedOut: () -> Unit = {}) {
    val api = ApiClient(baseUrl, tokens, transport, device, onSignedOut)
    val auth: AuthRepository = AuthRepositoryImpl(api, tokens, device)
    val tasks: TaskRepository = TaskRepositoryImpl(api)
    val planning: PlanningRepository = PlanningRepositoryImpl(api)
    val assistant: AssistantRepository = AssistantRepositoryImpl(api)
    val calendar: CalendarRepository = CalendarRepositoryImpl(api)
    val subscriptions: SubscriptionRepository = SubscriptionRepositoryImpl(api)
    val account: AccountRepository = AccountRepositoryImpl(api, tokens)
    val notifications: NotificationRepository = NotificationRepositoryImpl(api)
}
