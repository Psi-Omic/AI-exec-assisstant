package app.execassist.domain

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

private fun ent(pro: Boolean) = Entitlement(if (pro) "ENTITLEMENT_PRO" else "ENTITLEMENT_FREE", if (pro) "pro" else "free",
    if (pro) "ACTIVE" else null, null, pro, null, null, null, "acct", "https://play.google.com/store/account/subscriptions")

private class FakeSubs(private val script: MutableList<() -> Entitlement>) : SubscriptionRepository {
    var calls = 0
    override fun status() = ent(false)
    override fun verify(purchaseToken: String, productId: String): Entitlement { calls++; return script.removeAt(0)() }
    override fun sync(purchases: List<Pair<String, String>>) = ent(false)
    override fun features() = Features("free", emptyMap(), emptyMap())
    override fun usage() = throw UnsupportedOperationException()
    override fun plans() = throw UnsupportedOperationException()
    override fun event(name: String) {}
}

class VerifyPurchaseUseCaseTests {
    private val noSleep: (Long) -> Unit = {}

    @Test fun verifiedGrantsFromServerOnly() {
        val r = VerifyPurchaseUseCase(FakeSubs(mutableListOf({ ent(true) })), noSleep)("tok", "pro_subscription", false)
        assertTrue(r is VerifyPurchaseUseCase.Result.Verified)
    }

    @Test fun pendingPurchaseIsNeverSentForGranting() {
        val subs = FakeSubs(mutableListOf())
        assertEquals(VerifyPurchaseUseCase.Result.Pending, VerifyPurchaseUseCase(subs, noSleep)("tok", "p", playSaysPending = true))
        assertEquals(0, subs.calls)
    }

    @Test fun transientErrorsRetryThenDefer() {
        val outage = { throw AppError("play_unavailable", "later", 503) }
        val subs = FakeSubs(mutableListOf(outage, outage, outage))
        val r = VerifyPurchaseUseCase(subs, noSleep)("tok", "p", false)
        assertTrue(r is VerifyPurchaseUseCase.Result.Deferred)
        assertEquals(3, subs.calls)
    }

    @Test fun recoversAfterTransientError() {
        val subs = FakeSubs(mutableListOf({ throw AppError("offline", "no network") }, { ent(true) }))
        assertTrue(VerifyPurchaseUseCase(subs, noSleep)("tok", "p", false) is VerifyPurchaseUseCase.Result.Verified)
    }

    @Test fun rejectionIsFinal() {
        val subs = FakeSubs(mutableListOf({ throw AppError("purchase_owned_by_other_account", "no", 409) }))
        val r = VerifyPurchaseUseCase(subs, noSleep)("tok", "p", false)
        assertTrue(r is VerifyPurchaseUseCase.Result.Failed)
        assertEquals(1, subs.calls)
    }

    @Test fun serverSaysFreeMeansNoPro() {
        assertEquals(VerifyPurchaseUseCase.Result.Pending,
            VerifyPurchaseUseCase(FakeSubs(mutableListOf({ ent(false) })), noSleep)("tok", "p", false))
    }
}

class ReviewAndFormatTests {
    @Test fun partialPercentIsClampedOthersCleared() {
        var sent: List<ReviewEntry> = emptyList()
        val planning = object : PlanningRepository {
            override fun today(date: String?) = throw UnsupportedOperationException()
            override fun propose(selections: List<PlanSelection>, date: String?) = throw UnsupportedOperationException()
            override fun confirm(plan: PlanProposal) = 0
            override fun review(entries: List<ReviewEntry>, date: String?): ReviewResult { sent = entries; return ReviewResult(emptyList(), emptyList()) }
            override fun reschedule(tasks: List<String>, newDate: String, fromDate: String?) {}
        }
        SubmitReviewUseCase(planning)(listOf(ReviewEntry("T-1", ReviewOutcome.PARTIAL, 100),
            ReviewEntry("T-2", ReviewOutcome.COMPLETED, 40), ReviewEntry("T-3", ReviewOutcome.PARTIAL)))
        assertEquals(listOf(99, null, 50), sent.map { it.percentComplete })
    }

    @Test fun formats() {
        assertEquals("08:30", Format.hhmm("2026-10-01T08:30:00+05:30"))
        assertEquals("1h 30m", Format.minutes(90))
        assertEquals("2h", Format.minutes(120))
        assertEquals("45m", Format.minutes(45))
    }
}
