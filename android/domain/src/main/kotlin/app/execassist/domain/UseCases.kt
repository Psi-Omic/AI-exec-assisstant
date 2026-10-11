package app.execassist.domain

/**
 * Use cases hold the client-side rules that are more than a single repository call.
 * Authorization/entitlement decisions are NOT made here - the server is the authority.
 */

/** Handles a completed Google Play purchase: server verification with bounded retries. */
class VerifyPurchaseUseCase(private val subscriptions: SubscriptionRepository, private val sleeper: (Long) -> Unit = Thread::sleep) {
    sealed interface Result {
        data class Verified(val entitlement: Entitlement) : Result
        /** Play reported PENDING (e.g. cash payment): nothing is granted until it completes. */
        data object Pending : Result
        /** Server could not reach Play right now; the RTDN / sync job will finish it. Nothing is granted client-side. */
        data class Deferred(val message: String) : Result
        data class Failed(val error: AppError) : Result
    }

    operator fun invoke(purchaseToken: String, productId: String, playSaysPending: Boolean): Result {
        if (playSaysPending) return Result.Pending
        var delay = 1000L
        repeat(3) { attempt ->
            try {
                val e = subscriptions.verify(purchaseToken, productId)
                return if (e.isPro) Result.Verified(e) else Result.Pending
            } catch (e: AppError) {
                val transient = e.code == "play_unavailable" || e.isOffline || e.httpStatus >= 500
                if (!transient) return Result.Failed(e)
                if (attempt == 2) return Result.Deferred(e.message)
                sleeper(delay)
                delay *= 2
            }
        }
        return Result.Deferred("Verification pending")
    }
}

/** Uploads the device calendar window so planning and briefs can see meetings. */
class SyncCalendarUseCase(private val calendar: CalendarRepository) {
    operator fun invoke(windowStart: String, windowEnd: String, events: List<DeviceEvent>): Int =
        calendar.sync(windowStart, windowEnd, events.distinctBy { it.eventId }.take(1000))
}

/** Maps review answers to the server's review call, validating the percent only for partial work. */
class SubmitReviewUseCase(private val planning: PlanningRepository) {
    operator fun invoke(entries: List<ReviewEntry>, date: String? = null): ReviewResult {
        val clean = entries.map { e ->
            if (e.outcome == ReviewOutcome.PARTIAL) e.copy(percentComplete = (e.percentComplete ?: 50).coerceIn(1, 99))
            else e.copy(percentComplete = null)
        }
        require(clean.isNotEmpty()) { "Nothing to review" }
        return planning.review(clean, date)
    }
}

object Format {
    /** "2026-10-01T08:30:00+05:30" -> "08:30" */
    fun hhmm(iso: String?): String = if (iso != null && iso.length >= 16) iso.substring(11, 16) else ""
    fun minutes(m: Int?): String = when {
        m == null -> ""
        m < 60 -> "${m}m"
        m % 60 == 0 -> "${m / 60}h"
        else -> "${m / 60}h ${m % 60}m"
    }
}
