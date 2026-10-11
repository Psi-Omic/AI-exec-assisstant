package app.execassist.feature.subscription

import android.app.Activity
import android.content.Context
import app.execassist.core.BillingGateway
import app.execassist.core.PlanOffer
import app.execassist.core.PurchaseEvent
import app.execassist.domain.AppError
import app.execassist.domain.SubscriptionRepository
import app.execassist.domain.VerifyPurchaseUseCase
import com.android.billingclient.api.BillingClient
import com.android.billingclient.api.BillingClient.BillingResponseCode
import com.android.billingclient.api.BillingClient.ProductType
import com.android.billingclient.api.BillingClientStateListener
import com.android.billingclient.api.BillingFlowParams
import com.android.billingclient.api.BillingResult
import com.android.billingclient.api.PendingPurchasesParams
import com.android.billingclient.api.ProductDetails
import com.android.billingclient.api.Purchase
import com.android.billingclient.api.PurchasesUpdatedListener
import com.android.billingclient.api.QueryProductDetailsParams
import com.android.billingclient.api.QueryPurchasesParams
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import java.util.concurrent.ConcurrentHashMap
import kotlin.coroutines.resume

/**
 * Google Play Billing Library 9 integration.
 *
 * The app never grants Pro by itself: every purchase token goes to the backend, which verifies it with the
 * Play Developer API, acknowledges it, and returns the entitlement. Prices, periods and offers shown to the
 * user come from Play's ProductDetails.
 */
class PlayBillingManager(
    context: Context,
    private val subscriptions: SubscriptionRepository,
    private val scope: CoroutineScope,
) : BillingGateway, PurchasesUpdatedListener {

    private val _events = MutableSharedFlow<PurchaseEvent>(extraBufferCapacity = 8)
    override val events: SharedFlow<PurchaseEvent> = _events.asSharedFlow()
    private val details = ConcurrentHashMap<String, ProductDetails>()

    private val client: BillingClient = BillingClient.newBuilder(context.applicationContext)
        .setListener(this)
        .enablePendingPurchases(PendingPurchasesParams.newBuilder().enableOneTimeProducts().build())
        .enableAutoServiceReconnection()
        .build()

    private suspend fun ready(): Boolean {
        if (client.isReady) return true
        return suspendCancellableCoroutine { cont ->
            client.startConnection(object : BillingClientStateListener {
                override fun onBillingSetupFinished(billingResult: BillingResult) {
                    if (cont.isActive) cont.resume(billingResult.responseCode == BillingResponseCode.OK)
                }
                override fun onBillingServiceDisconnected() { /* auto reconnection is enabled */ }
            })
        }
    }

    override suspend fun offers(productIds: List<String>): List<PlanOffer> {
        if (productIds.isEmpty() || !ready()) return emptyList()
        val params = QueryProductDetailsParams.newBuilder().setProductList(productIds.map {
            QueryProductDetailsParams.Product.newBuilder().setProductId(it).setProductType(ProductType.SUBS).build()
        }).build()
        val list: List<ProductDetails> = suspendCancellableCoroutine { cont ->
            client.queryProductDetailsAsync(params) { result, queryResult ->
                if (!cont.isActive) return@queryProductDetailsAsync
                cont.resume(if (result.responseCode == BillingResponseCode.OK) queryResult.productDetailsList else emptyList())
            }
        }
        val out = ArrayList<PlanOffer>()
        for (pd in list) {
            details[pd.productId] = pd
            // Offers returned are the ones this user is eligible for. Per base plan, prefer an eligible
            // introductory offer (e.g. free trial) over the plain base plan.
            val byBasePlan = (pd.subscriptionOfferDetails ?: emptyList()).groupBy { it.basePlanId }
            for ((basePlan, offers) in byBasePlan) {
                val chosen = offers.firstOrNull { it.offerId != null } ?: offers.first()
                val phases = chosen.pricingPhases.pricingPhaseList
                val recurring = phases.last()
                val intro = phases.dropLast(1).firstOrNull()?.let { p ->
                    if (p.priceAmountMicros == 0L) "${periodLabel(p.billingPeriod, adjective = true)} free trial"
                    else "${p.formattedPrice} for the first ${periodLabel(p.billingPeriod)}"
                }
                out.add(PlanOffer(pd.productId, basePlan, chosen.offerToken, pd.name, recurring.formattedPrice,
                    recurring.billingPeriod, intro))
            }
        }
        return out.sortedBy { if (it.billingPeriod.endsWith("Y")) 1 else 0 }
    }

    override fun launch(activity: Activity, offer: PlanOffer, obfuscatedAccountId: String): Boolean {
        val pd = details[offer.productId] ?: return false
        val flow = BillingFlowParams.newBuilder()
            .setProductDetailsParamsList(listOf(BillingFlowParams.ProductDetailsParams.newBuilder()
                .setProductDetails(pd).setOfferToken(offer.offerToken).build()))
            // binds the purchase to this account; the backend rejects tokens bound to someone else
            .setObfuscatedAccountId(obfuscatedAccountId)
        activePurchase?.takeIf { it.products.contains(offer.productId) }?.let { current ->
            // switching monthly <-> annual: replace the existing subscription instead of buying a second one
            flow.setSubscriptionUpdateParams(BillingFlowParams.SubscriptionUpdateParams.newBuilder()
                .setOldPurchaseToken(current.purchaseToken)
                .setSubscriptionReplacementMode(BillingFlowParams.SubscriptionUpdateParams.ReplacementMode.WITH_TIME_PRORATION)
                .build())
        }
        return client.launchBillingFlow(activity, flow.build()).responseCode == BillingResponseCode.OK
    }

    @Volatile private var activePurchase: Purchase? = null

    override fun onPurchasesUpdated(result: BillingResult, purchases: MutableList<Purchase>?) {
        when (result.responseCode) {
            BillingResponseCode.OK -> purchases.orEmpty().forEach(::handle)
            BillingResponseCode.USER_CANCELED -> _events.tryEmit(PurchaseEvent.Cancelled)
            BillingResponseCode.ITEM_ALREADY_OWNED -> scope.launch { _events.emit(restore()) }
            else -> _events.tryEmit(PurchaseEvent.Failed("Google Play couldn't complete the purchase (${result.debugMessage})."))
        }
    }

    private fun handle(purchase: Purchase) {
        if (purchase.purchaseState == Purchase.PurchaseState.PENDING) {
            _events.tryEmit(PurchaseEvent.Pending)
            return
        }
        if (purchase.purchaseState != Purchase.PurchaseState.PURCHASED) return
        activePurchase = purchase
        scope.launch {
            val r = withContext(Dispatchers.IO) {
                VerifyPurchaseUseCase(subscriptions)(purchase.purchaseToken, purchase.products.first(), playSaysPending = false)
            }
            _events.emit(when (r) {
                is VerifyPurchaseUseCase.Result.Verified -> PurchaseEvent.Verified(r.entitlement.tier)
                is VerifyPurchaseUseCase.Result.Pending -> PurchaseEvent.Pending
                is VerifyPurchaseUseCase.Result.Deferred -> PurchaseEvent.Deferred(
                    "Your purchase went through. We're confirming it with Google Play; Pro will unlock shortly.")
                is VerifyPurchaseUseCase.Result.Failed -> PurchaseEvent.Failed(r.error.message)
            })
        }
    }

    override suspend fun restore(): PurchaseEvent {
        if (!ready()) return PurchaseEvent.Failed("Google Play isn't available on this device.")
        val purchases: List<Purchase> = suspendCancellableCoroutine { cont ->
            client.queryPurchasesAsync(QueryPurchasesParams.newBuilder().setProductType(ProductType.SUBS).build()) { result, list ->
                if (cont.isActive) cont.resume(if (result.responseCode == BillingResponseCode.OK) list else emptyList())
            }
        }
        activePurchase = purchases.firstOrNull { it.purchaseState == Purchase.PurchaseState.PURCHASED }
        return try {
            val e = withContext(Dispatchers.IO) {
                subscriptions.sync(purchases.filter { it.purchaseState == Purchase.PurchaseState.PURCHASED }
                    .map { it.purchaseToken to it.products.first() })
            }
            PurchaseEvent.Verified(e.tier)
        } catch (e: AppError) {
            PurchaseEvent.Failed(e.message)
        }
    }

    companion object {
        /** ISO-8601 period -> "month", "year", "3 months", "7-day"... */
        fun periodLabel(iso: String, adjective: Boolean = false): String {
            val m = Regex("""P(\d+)([DWMY])""").matchEntire(iso) ?: return iso
            val n = m.groupValues[1].toInt()
            val unit = mapOf("D" to "day", "W" to "week", "M" to "month", "Y" to "year")[m.groupValues[2]]!!
            return when {
                adjective -> "$n-$unit"
                n == 1 -> unit
                else -> "$n ${unit}s"
            }
        }
    }
}
