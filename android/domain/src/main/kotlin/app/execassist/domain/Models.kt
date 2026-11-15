package app.execassist.domain

/** Domain models. Pure Kotlin: no Android, no network, no JSON. Dates/times are ISO-8601 strings from the server. */

data class User(
    val id: String, val email: String, val displayName: String?, val timezone: String,
    val morningTime: String, val eveningTime: String,
)

data class ProjectRef(val id: String, val ref: String, val name: String)

data class Project(
    val id: String, val ref: String, val name: String, val description: String?, val status: String,
    val priority: String, val deadline: String?,
)

data class Subtask(
    val id: String, val taskId: String, val title: String, val status: String, val orderIndex: Int,
    val estimateMinutes: Int?, val completedAt: String?,
) {
    val done: Boolean get() = status == TaskStatus.COMPLETED
}

data class TaskItem(
    val id: String, val ref: String, val title: String, val status: String, val priority: String,
    val deadline: String?, val plannedDate: String?, val plannedStart: String?, val plannedEnd: String?,
    val percentComplete: Int, val estimateMinutes: Int?, val actualMinutes: Int, val project: ProjectRef?,
    val nextAction: String?, val blocker: String?, val target: String?, val subtaskProgress: String,
    val description: String? = null, val notes: String? = null, val subtasks: List<Subtask> = emptyList(),
) {
    val isOpen: Boolean get() = status !in TaskStatus.CLOSED
}

object TaskStatus {
    const val NOT_STARTED = "Not Started"
    const val PLANNED = "Planned"
    const val IN_PROGRESS = "In Progress"
    const val BLOCKED = "Blocked"
    const val COMPLETED = "Completed"
    const val CANCELLED = "Cancelled"
    const val DEFERRED = "Deferred"
    val ALL = listOf(NOT_STARTED, PLANNED, IN_PROGRESS, BLOCKED, COMPLETED, CANCELLED, DEFERRED)
    val CLOSED = setOf(COMPLETED, CANCELLED)
}

val PRIORITIES = listOf("Critical", "High", "Medium", "Low")

data class NewTask(
    val title: String, val projectId: String? = null, val description: String? = null, val priority: String = "Medium",
    val deadline: String? = null, val estimateMinutes: Int? = null, val subtasks: List<String> = emptyList(),
    val force: Boolean = false,
)

data class CalendarEventItem(
    val eventId: String, val title: String, val start: String, val end: String, val attendees: List<String>,
    val location: String?, val allDay: Boolean, val busy: Boolean,
)

data class TimeBlockItem(
    val id: String, val taskId: String, val taskRef: String?, val title: String?, val date: String,
    val start: String, val end: String, val status: String,
)

data class DailyLogItem(
    val id: String, val date: String, val taskId: String, val plannedTarget: String?, val actualResult: String?,
    val effortMinutes: Int?, val status: String?, val blocker: String?, val nextAction: String?,
)

data class Conflict(val a: String, val b: String, val from: String, val to: String)

data class TodayCounts(val open: Int, val overdue: Int, val dueThisWeek: Int, val meetings: Int)

data class Today(
    val date: String, val weekday: String, val timezone: String, val calendarLastSynced: String?,
    val events: List<CalendarEventItem>, val counts: TodayCounts, val overdue: List<TaskItem>,
    val dueSoon: List<TaskItem>, val highPriority: List<TaskItem>, val inProgress: List<TaskItem>,
    val blocked: List<TaskItem>, val plannedForDay: List<TaskItem>, val timeBlocks: List<TimeBlockItem>,
    val dailyLog: List<DailyLogItem>, val conflicts: List<Conflict>?,
)

data class PlanSelection(val task: String, val minutes: Int? = null, val target: String? = null)

data class ProposedBlock(
    val taskId: String, val taskRef: String?, val title: String, val start: String, val end: String, val minutes: Int,
    val target: String?,
)

data class Unscheduled(val taskRef: String?, val title: String, val requestedMinutes: Int, val scheduledMinutes: Int, val reason: String)

data class PlanProposal(
    val date: String, val blocks: List<ProposedBlock>, val unscheduled: List<Unscheduled>, val notes: List<String>,
    val freeMinutes: Int, val capacityMinutes: Int, val requestedMinutes: Int, val overCapacity: Boolean,
)

enum class ReviewOutcome(val wire: String, val label: String) {
    COMPLETED("completed", "Done"), PARTIAL("partial", "Partly done"), NOT_STARTED("not_started", "Didn't start"),
    BLOCKED("blocked", "Blocked"), CANCELLED("cancelled", "Dropped")
}

data class ReviewEntry(
    val task: String, val outcome: ReviewOutcome, val percentComplete: Int? = null, val effortMinutes: Int? = null,
    val actualResult: String? = null, val blocker: String? = null, val nextAction: String? = null,
)

data class RescheduleSuggestion(
    val task: String, val title: String, val percentComplete: Int, val remainingMinutes: Int?, val suggestedDate: String,
    val deadline: String?, val warning: String?,
)

data class ReviewResult(val tasks: List<TaskItem>, val suggestions: List<RescheduleSuggestion>)

data class ChatMessage(val id: Long, val role: String, val content: String, val createdAt: String)

data class Quota(val used: Int, val limit: Int, val remaining: Int)

data class ChatReply(val reply: String, val toolsUsed: List<String>, val workflowMode: String, val workflowPhase: String?,
                     val dayQuota: Quota?)

data class MeetingItem(
    val id: String, val ref: String, val title: String, val start: String, val end: String, val attendees: List<String>,
    val location: String?, val hasBrief: Boolean,
)

data class MeetingBrief(val meeting: MeetingItem, val brief: String, val foundContext: Boolean, val preparation: List<String>)

data class Entitlement(
    val entitlement: String, val tier: String, val status: String?, val expiresAt: String?, val autoRenewing: Boolean,
    val productId: String?, val basePlanId: String?, val needsAttention: String?, val obfuscatedAccountId: String,
    val manageUrl: String,
) {
    val isPro: Boolean get() = entitlement == "ENTITLEMENT_PRO"
}

data class Features(val tier: String, val features: Map<String, Boolean>, val limits: Map<String, Int>) {
    fun has(feature: String) = features[feature] == true
    val isPro: Boolean get() = tier == "pro"
}

data class UsageSummary(val tier: String, val aiDay: Quota, val aiMonth: Quota, val activeTasks: Quota, val activeProjects: Quota)

data class ProductConfig(val productId: String, val basePlans: List<String>)

data class PaywallText(
    val title: String, val benefits: List<String>, val footnote: String, val renewalTerms: String,
    val termsUrl: String, val privacyUrl: String,
)

data class PlansInfo(val products: List<ProductConfig>, val paywall: PaywallText)

data class AppNotification(
    val kind: String, val key: String, val title: String, val body: String, val replyEnabled: Boolean,
    /** Meetings: start time (ISO) and title, so the server reminder merges with the phone's own alarm. */
    val at: String? = null, val subject: String? = null,
)

data class PendingNotifications(
    val notifications: List<AppNotification>, val nextCheckAt: String,
    /** Exact times (ISO) of the next morning / evening check-ins; the phone sets alarms for them. */
    val morningAt: String? = null, val eveningAt: String? = null,
)

data class DeviceEvent(
    val eventId: String, val title: String, val start: String, val end: String, val allDay: Boolean, val busy: Boolean,
    val location: String?, val attendees: List<String>, val description: String?,
)

/** Error surfaced to the UI. `code` mirrors the server's machine-readable code (e.g. pro_required, limit_reached). */
class AppError(val code: String, override val message: String, val httpStatus: Int = 0,
               val details: Map<String, Any?> = emptyMap()) : Exception(message) {
    val isProRequired get() = code == "pro_required"
    val isOffline get() = code == "offline"
}


/** The user's Google Sheet log (Tasks + Log tabs in their own Drive). */
data class GoogleSheetStatus(val connected: Boolean, val available: Boolean, val email: String?, val sheetUrl: String?,
                             val lastSyncedAt: String?, val error: String?)

/** Result of Settings > Check assistant connection. ai: ok | not_configured | key_rejected | no_credit | ... */
data class AiCheck(val ai: String, val model: String, val message: String) {
    val ok get() = ai == "ok"
}
