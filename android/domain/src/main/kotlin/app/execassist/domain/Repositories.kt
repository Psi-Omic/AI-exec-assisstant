package app.execassist.domain

/**
 * Repository contracts. Calls are blocking and must run off the main thread (ViewModels use
 * Dispatchers.IO). Failures throw [AppError].
 */
interface AuthRepository {
    fun isSignedIn(): Boolean
    fun register(email: String, password: String, displayName: String?, timezone: String): User
    fun login(email: String, password: String): User
    fun logout()
    fun me(): User
}

interface TaskRepository {
    fun list(query: String? = null, includeClosed: Boolean = false, projectId: String? = null): List<TaskItem>
    fun get(id: String): TaskItem
    fun create(task: NewTask): TaskItem
    fun update(id: String, changes: Map<String, Any?>): TaskItem
    fun delete(id: String)
    fun addSubtask(taskId: String, title: String): Subtask
    fun setSubtaskStatus(subtaskId: String, status: String): Subtask
    fun projects(includeClosed: Boolean = false): List<Project>
    fun createProject(name: String, deadline: String? = null): Project
}

interface PlanningRepository {
    fun today(date: String? = null): Today
    fun propose(selections: List<PlanSelection>, date: String? = null): PlanProposal
    fun confirm(plan: PlanProposal): Int
    fun review(entries: List<ReviewEntry>, date: String? = null): ReviewResult
    fun reschedule(tasks: List<String>, newDate: String, fromDate: String?)
}

interface AssistantRepository {
    /** voice = spoken conversation: the server answers in a few short sentences without formatting. */
    fun send(message: String, voice: Boolean = false): ChatReply
    fun history(limit: Int = 60): List<ChatMessage>
    fun startMorning(): ChatReply
    fun startEvening(): ChatReply
    /** Spoken wake-up briefing: open tasks, today's meetings, what's urgent. */
    fun briefing(): ChatReply
    /** Spoken evening check-in: what got done today, what's left, what tomorrow holds. */
    fun eveningBriefing(): ChatReply
    fun check(): AiCheck
    /** Report an assistant reply; reason is one of offensive, harmful, inaccurate, other. */
    fun report(messageId: Long?, excerpt: String, reason: String)
}

interface CalendarRepository {
    fun sync(windowStart: String, windowEnd: String, events: List<DeviceEvent>): Int
    fun upcomingMeetings(hours: Int = 48): List<MeetingItem>
    fun brief(meetingId: String): MeetingBrief
    fun addNotes(meetingId: String, notes: String)
}

interface SubscriptionRepository {
    fun status(): Entitlement
    fun verify(purchaseToken: String, productId: String): Entitlement
    fun sync(purchases: List<Pair<String, String>>): Entitlement
    fun features(): Features
    fun usage(): UsageSummary
    fun plans(): PlansInfo
    fun event(name: String)
}

interface AccountRepository {
    fun preferences(): Map<String, String>
    fun updatePreferences(values: Map<String, String>): Map<String, String>
    fun exportData(): String
    fun deleteAccount(password: String): String?
    fun googleStatus(): GoogleSheetStatus
    /** Browser URL that starts connecting Google Sheets. */
    fun googleConnectLink(): String
    fun googleSyncNow(): GoogleSheetStatus
    fun googleDisconnect()
}

interface NotificationRepository {
    fun pending(): PendingNotifications
}
