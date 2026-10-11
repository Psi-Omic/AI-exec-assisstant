package app.execassist.data

import app.execassist.data.json.Json
import app.execassist.domain.AppError
import app.execassist.domain.DeviceEvent
import app.execassist.domain.NewTask
import app.execassist.domain.PlanSelection
import app.execassist.domain.ReviewEntry
import app.execassist.domain.ReviewOutcome
import app.execassist.domain.SubmitReviewUseCase
import app.execassist.domain.VerifyPurchaseUseCase
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZonedDateTime
import java.util.UUID

/**
 * End-to-end test of the Android data layer against a running backend.
 * Runs only when LIVE_API_URL is set (e.g. http://127.0.0.1:8765); otherwise it is a no-op.
 */
class LiveBackendTests {
    private val base = System.getenv("LIVE_API_URL")

    @Test
    fun fullVerticalSlice() {
        if (base == null) return
        val tokens = InMemoryTokenStore()
        var signedOut = false
        val g = DataGraph(base, tokens, "test-device", onSignedOut = { signedOut = true })
        val tz = "Asia/Kolkata"
        val email = "it-${UUID.randomUUID().toString().take(8)}@example.com"

        // auth
        val user = g.auth.register(email, "correct horse battery", "Ani", tz)
        assertEquals(email, user.email)
        assertTrue(g.auth.isSignedIn())

        // tasks + subtasks (PATCH goes through the method-override tunnel)
        val t = g.tasks.create(NewTask("Finish the export model", estimateMinutes = 240,
            subtasks = listOf("data cleaning", "modelling", "validation")))
        assertEquals("T-1", t.ref)
        assertEquals(3, t.subtasks.size)
        val updated = g.tasks.update(t.id, mapOf("percent_complete" to 40))
        assertEquals("In Progress", updated.status)
        g.tasks.setSubtaskStatus(t.subtasks[0].id, "Completed")
        assertEquals("1/3", g.tasks.get(t.id).subtaskProgress)
        try { g.tasks.create(NewTask("finish export model")); throw AssertionError("expected duplicate") }
        catch (e: AppError) { assertEquals("possible_duplicate", e.code) }

        // calendar sync (device -> backend), today, deterministic plan + confirm
        val today = ZonedDateTime.now(ZoneId.of(tz)).toLocalDate()
        val start = today.atStartOfDay(ZoneId.of(tz))
        val meetingStart = start.plusHours(23).plusMinutes(30) // late so it doesn't collide with 'now'
        g.calendar.sync(start.toOffsetDateTime().toString(), start.plusDays(14).toOffsetDateTime().toString(), listOf(
            DeviceEvent("dev-1", "Partner meeting", meetingStart.toOffsetDateTime().toString(),
                meetingStart.plusMinutes(20).toOffsetDateTime().toString(), false, true, "Zoom", listOf("p@x.com"), null)))
        val snap = g.planning.today()
        assertEquals(1, snap.counts.meetings)
        assertEquals(today.toString(), snap.date)
        val tomorrow = today.plusDays(1).toString()
        val plan = g.planning.propose(listOf(PlanSelection(t.ref, 60, "baseline fitted")), tomorrow)
        assertTrue(plan.blocks.isNotEmpty())
        assertEquals(1, g.planning.confirm(plan))
        assertEquals(1, g.planning.today(tomorrow).timeBlocks.size)

        // evening review + reschedule (deadline never changes)
        val review = SubmitReviewUseCase(g.planning)(listOf(ReviewEntry(t.ref, ReviewOutcome.PARTIAL, 60, effortMinutes = 45,
            blocker = "waiting on data")), tomorrow)
        assertEquals(60, review.tasks[0].percentComplete)
        assertTrue(review.suggestions.isNotEmpty())
        g.planning.reschedule(listOf(t.ref), LocalDate.parse(tomorrow).plusDays(1).toString(), tomorrow)

        // AI chat -> backend -> (mock) OpenAI over HTTPS client -> validated tool -> DB
        val reply = g.assistant.send("Add finish the CDA review by Friday, about 2 hours")
        assertTrue(reply.reply, reply.reply.startsWith("Added T-2"))
        assertEquals(listOf("create_task"), reply.toolsUsed)
        assertEquals(1, reply.dayQuota!!.used)
        assertEquals(listOf("user", "assistant"), g.assistant.history().map { it.role })

        // free tier gates are enforced by the server
        assertEquals("free", g.subscriptions.features().tier)
        val meeting = g.calendar.upcomingMeetings(48).first()
        try { g.calendar.brief(meeting.id); throw AssertionError("expected pro_required") }
        catch (e: AppError) { assertTrue(e.isProRequired) }
        try { g.assistant.startMorning(); throw AssertionError("expected pro_required") }
        catch (e: AppError) { assertTrue(e.isProRequired) }

        // purchase -> backend verification -> Pro
        val status = g.subscriptions.status()
        val token = "it-token-" + UUID.randomUUID()
        seedPurchase(token, status.obfuscatedAccountId)
        val result = VerifyPurchaseUseCase(g.subscriptions)(token, "pro_subscription", playSaysPending = false)
        assertTrue(result is VerifyPurchaseUseCase.Result.Verified)
        assertTrue(g.subscriptions.features().isPro)
        assertEquals("annual", g.subscriptions.status().basePlanId)
        assertTrue(g.calendar.brief(meeting.id).brief.contains("Partner meeting"))
        assertTrue(g.assistant.startMorning().reply.startsWith("Good morning"))
        assertTrue(g.subscriptions.sync(listOf(token to "pro_subscription")).isPro) // restore is idempotent
        assertTrue(g.subscriptions.plans().paywall.benefits.isNotEmpty())

        // expired access token -> transparent refresh
        tokens.save("expired.or.garbage", tokens.refreshToken!!)
        assertEquals(email, g.auth.me().email)

        // preferences, notifications, export
        val prefs = g.account.updatePreferences(mapOf("morning_time" to "07:45", "quiet_start" to "23:00", "work_end" to "17:30"))
        assertEquals("07:45", prefs["morning_time"]); assertEquals("23:00", prefs["quiet_start"]); assertEquals("17:30", prefs["work_end"])
        assertTrue(g.notifications.pending().nextCheckAt.isNotEmpty())
        assertTrue(g.account.exportData().contains("Finish the export model"))

        // account deletion (DELETE with body goes through the override tunnel)
        assertTrue(g.account.deleteAccount("correct horse battery")!!.contains("Google Play"))
        assertTrue(!g.auth.isSignedIn())
        try { g.tasks.list(); throw AssertionError("expected auth failure") } catch (e: AppError) { assertEquals(401, e.httpStatus) }
        println("LIVE OK signedOutCallback=$signedOut")
    }

    private fun seedPurchase(token: String, accountId: String) {
        UrlConnectionTransport().execute("POST", "$base/__test/seed_purchase", emptyMap(),
            Json.stringify(mapOf("token" to token, "account_id" to accountId)))
    }
}
