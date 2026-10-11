package app.execassist.core

import android.app.Activity
import androidx.compose.runtime.staticCompositionLocalOf
import app.execassist.domain.AccountRepository
import app.execassist.domain.AppError
import app.execassist.domain.AssistantRepository
import app.execassist.domain.AuthRepository
import app.execassist.domain.CalendarRepository
import app.execassist.domain.DeviceEvent
import app.execassist.domain.NotificationRepository
import app.execassist.domain.PlanningRepository
import app.execassist.domain.SubscriptionRepository
import app.execassist.domain.TaskRepository
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.withContext

/** Dependency graph shared by the feature modules (manual DI; implemented in :app). */
interface AppGraph {
    val auth: AuthRepository
    val tasks: TaskRepository
    val planning: PlanningRepository
    val assistant: AssistantRepository
    val calendar: CalendarRepository
    val subscriptions: SubscriptionRepository
    val account: AccountRepository
    val notifications: NotificationRepository
    val deviceCalendar: DeviceCalendar
    val billing: BillingGateway
    val background: BackgroundWork
    /** false once the session is gone (logout, refresh failure, account deletion). */
    val signedIn: StateFlow<Boolean>
    fun onSignedIn()
    fun onSignedOut()
    val appVersion: String
}

val LocalAppGraph = staticCompositionLocalOf<AppGraph> { error("AppGraph not provided") }

/** Reads the phone's calendars (CalendarContract). Implemented in :feature-calendar. */
interface DeviceCalendar {
    fun hasPermission(): Boolean
    fun readWindow(startMillis: Long, endMillis: Long): List<DeviceEvent>
}

/** Scheduling of background work (notification polling, calendar sync). Implemented in :app with WorkManager. */
interface BackgroundWork {
    fun scheduleAll()
    fun syncCalendarNow()
    fun cancelAll()
}

/** Offer shown on the paywall. All price text comes from Google Play, never from our server. */
data class PlanOffer(
    val productId: String,
    val basePlanId: String,
    val offerToken: String,
    val title: String,
    val formattedPrice: String,
    val billingPeriod: String,       // ISO-8601 e.g. P1M / P1Y
    val introText: String?,          // e.g. "7-day free trial"
)

sealed interface PurchaseEvent {
    data object Pending : PurchaseEvent
    data object Cancelled : PurchaseEvent
    data class Verified(val tier: String) : PurchaseEvent
    data class Deferred(val message: String) : PurchaseEvent
    data class Failed(val message: String) : PurchaseEvent
}

/** Google Play Billing wrapper. Implemented in :feature-subscription. */
interface BillingGateway {
    val events: kotlinx.coroutines.flow.SharedFlow<PurchaseEvent>
    suspend fun offers(productIds: List<String>): List<PlanOffer>
    fun launch(activity: Activity, offer: PlanOffer, obfuscatedAccountId: String): Boolean
    /** Restore / re-sync: sends every active Play subscription on this device to the backend. */
    suspend fun restore(): PurchaseEvent
}

suspend fun <T> io(block: () -> T): T = withContext(Dispatchers.IO) { block() }

/** Human message for any failure. */
fun Throwable.userMessage(): String = when (this) {
    is AppError -> message
    else -> "Something went wrong. Please try again."
}
