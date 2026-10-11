package app.execassist.feature.subscription

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import app.execassist.core.AppGraph
import app.execassist.core.LocalAppGraph
import app.execassist.core.PlanOffer
import app.execassist.core.PurchaseEvent
import app.execassist.core.io
import app.execassist.core.ui.Loading
import app.execassist.core.userMessage
import app.execassist.domain.Entitlement
import app.execassist.domain.PlansInfo
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class PaywallState(
    val loading: Boolean = true, val plans: PlansInfo? = null, val entitlement: Entitlement? = null,
    val offers: List<PlanOffer> = emptyList(), val status: String? = null, val busy: Boolean = false,
)

class PaywallViewModel(private val graph: AppGraph) : ViewModel() {
    private val _s = MutableStateFlow(PaywallState())
    val state = _s.asStateFlow()

    init {
        viewModelScope.launch { graph.billing.events.collect(::onEvent) }
        load()
        viewModelScope.launch { io { graph.subscriptions.event("paywall_viewed") } }
    }

    fun load() = viewModelScope.launch {
        try {
            val (plans, ent) = io { graph.subscriptions.plans() to graph.subscriptions.status() }
            val offers = graph.billing.offers(plans.products.map { it.productId })
            _s.update { it.copy(loading = false, plans = plans, entitlement = ent, offers = offers,
                status = if (offers.isEmpty()) "Plans are unavailable right now (Google Play not reachable or not set up on this device)." else null) }
        } catch (e: Exception) { _s.update { it.copy(loading = false, status = e.userMessage()) } }
    }

    private suspend fun onEvent(e: PurchaseEvent) {
        val msg = when (e) {
            PurchaseEvent.Pending -> "Your payment is pending. Pro unlocks once Google Play confirms it."
            PurchaseEvent.Cancelled -> null
            is PurchaseEvent.Verified -> if (e.tier == "pro") "You're on Pro. Thank you!" else "No active Pro subscription found for this account."
            is PurchaseEvent.Deferred -> e.message
            is PurchaseEvent.Failed -> e.message
        }
        val ent = runCatching { io { graph.subscriptions.status() } }.getOrNull()
        _s.update { it.copy(status = msg, busy = false, entitlement = ent ?: it.entitlement) }
    }

    fun buy(activity: Activity, offer: PlanOffer) {
        val acct = _s.value.entitlement?.obfuscatedAccountId ?: return
        _s.update { it.copy(busy = true, status = null) }
        if (!graph.billing.launch(activity, offer, acct)) _s.update { it.copy(busy = false, status = "Couldn't open Google Play checkout.") }
    }

    fun restore() = viewModelScope.launch {
        _s.update { it.copy(busy = true, status = null) }
        onEvent(graph.billing.restore())
    }
}

private fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}

/** Informative paywall: clear price, billing period, renewal terms and how to cancel. No dark patterns. */
@Composable
fun PaywallScreen(onClose: () -> Unit) {
    val graph = LocalAppGraph.current
    val vm: PaywallViewModel = viewModel(factory = viewModelFactory { initializer { PaywallViewModel(graph) } })
    val s by vm.state.collectAsStateWithLifecycle()
    val context = LocalContext.current
    if (s.loading) { Loading(); return }
    val p = s.plans?.paywall
    fun open(url: String) = context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        TextButton(onClick = onClose) { Text("Close") }
        Text(p?.title ?: "Pro", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
        s.entitlement?.takeIf { it.isPro }?.let { e ->
            Card(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp)) {
                    Text("You're on Pro", fontWeight = FontWeight.SemiBold)
                    val date = e.expiresAt?.take(10)
                    Text(when {
                        e.needsAttention == "payment_issue" -> "There's a problem with your payment method. Fix it in Google Play to keep Pro."
                        e.autoRenewing -> "Renews on $date."
                        else -> "Cancelled - Pro stays active until $date."
                    })
                }
            }
        }
        s.entitlement?.takeIf { !it.isPro && it.needsAttention == "payment_issue" }?.let {
            Text("Your subscription is on hold because of a payment problem. Update your payment method in Google Play to restore Pro.",
                color = MaterialTheme.colorScheme.error)
        }
        p?.benefits?.forEach { Text("✓ $it") }
        p?.footnote?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall) }

        s.offers.forEach { o ->
            Card(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text("${o.formattedPrice} / ${PlayBillingManager.periodLabel(o.billingPeriod)}",
                        style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.SemiBold)
                    Text(if (o.billingPeriod.endsWith("Y")) "Billed yearly, renews automatically" else "Billed monthly, renews automatically",
                        style = MaterialTheme.typography.bodySmall)
                    o.introText?.let { Text("$it, then ${o.formattedPrice} / ${PlayBillingManager.periodLabel(o.billingPeriod)}") }
                    val current = s.entitlement?.isPro == true && s.entitlement?.basePlanId == o.basePlanId
                    Button(enabled = !s.busy && !current, onClick = { context.findActivity()?.let { vm.buy(it, o) } },
                        modifier = Modifier.fillMaxWidth()) {
                        Text(when {
                            current -> "Current plan"
                            s.entitlement?.isPro == true -> "Switch to this plan"
                            else -> "Start Pro"
                        })
                    }
                }
            }
        }
        s.status?.let { Text(it, color = MaterialTheme.colorScheme.primary) }
        p?.renewalTerms?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
        OutlinedButton(onClick = { vm.restore() }, enabled = !s.busy, modifier = Modifier.fillMaxWidth()) { Text("Restore purchases") }
        OutlinedButton(onClick = { s.entitlement?.manageUrl?.let(::open) }, modifier = Modifier.fillMaxWidth()) {
            Text("Manage subscription in Google Play")
        }
        Row {
            TextButton(onClick = { p?.termsUrl?.let(::open) }) { Text("Terms") }
            Text("|", Modifier.padding(top = 12.dp))
            TextButton(onClick = { p?.privacyUrl?.let(::open) }) { Text("Privacy") }
        }
    }
}
