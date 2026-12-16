/**
 * Tests for the required-argument contract and the cost-aware message form.
 *
 * The research claim these encode: a lossy representation is only acceptable
 * if it still carries every required parameter name, and the choice between
 * representations must be made on the real message -- not on a hint computed
 * before the message exists.
 */
package agentbudget4cj

import std.unittest.*
import std.unittest.testmacro.*
import std.collection.*

func reqs(names: Array<String>): ArrayList<String> {
    let out = ArrayList<String>()
    for (n in names) {
        out.add(n)
    }
    return out
}

func noReqs(): ArrayList<String> {
    return ArrayList<String>()
}

func sampleMsg(payload: String): AgentMsg {
    return AgentMsg("planner", "executor", "instruction", payload)
}

// ---------------------------------------------------------------------------
// Guarantee: required names survive truncation, without inventing any
// ---------------------------------------------------------------------------

@Test
public func testLegacySummaryUnchangedWithEmptyRequired() {
    let m = sampleMsg("{\"title\":\"x\",\"start\":\"y\"}")
    let c = Codec(40)
    @Expect(c.encodeRequired(m, MsgForm.Summary, noReqs()), c.encode(m, MsgForm.Summary))
    @Expect(c.encodeRequired(m, MsgForm.Natural, noReqs()), c.encode(m, MsgForm.Natural))
    @Expect(c.encodeRequired(m, MsgForm.Structured, noReqs()), c.encode(m, MsgForm.Structured))
}

@Test
public func testGuaranteedSummaryKeepsNamesAtBudgetOne() {
    let c = Codec(1)
    let m = sampleMsg("{\"title\":\"x\",\"start\":\"y\"}")
    let out = c.encodeRequired(m, MsgForm.Summary, reqs(["title", "start"]))
    @Expect(out, "[planner->executor] instruction: REQ:title,start {")
}

@Test
public func testGuaranteedHeaderOnlyListsAtRiskNames() {
    // First 15 runes of the payload end inside `"start"`, so only `start` is
    // about to be lost.
    let c = Codec(15)
    let m = sampleMsg("{\"title\":\"x\",\"start\":\"y\"}")
    let out = c.encodeRequired(m, MsgForm.Summary, reqs(["title", "start"]))
    @Expect(out.contains("REQ:start"), true)
    @Expect(out.contains("REQ:title"), false)
}

@Test
public func testGuaranteedSummaryDoesNotInventAbsentNames() {
    // `start` is required but the payload never produced it: re-attaching it
    // would hide an upstream planner bug, so only `title` may appear.
    let c = Codec(1)
    let m = sampleMsg("{\"title\":\"x\"}")
    let out = c.encodeRequired(m, MsgForm.Summary, reqs(["title", "start"]))
    @Expect(out.contains("REQ:title"), true)
    @Expect(out.contains("start"), false)
}

@Test
public func testNoHeaderWhenBudgetDoesNotTruncate() {
    let c = Codec(1000)
    let m = sampleMsg("{\"title\":\"x\",\"start\":\"y\"}")
    let r = reqs(["title", "start"])
    @Expect(c.encodeRequired(m, MsgForm.Summary, r), c.encode(m, MsgForm.Summary))
    @Expect(c.costRequired(m, MsgForm.Summary, r), c.cost(m, MsgForm.Summary))
}

@Test
public func testHeaderIsOutsidePayloadBudget() {
    let c = Codec(5)
    let m = AgentMsg("a", "b", "i", "0123456789title")
    let out = c.encodeRequired(m, MsgForm.Summary, reqs(["title"]))
    @Expect(out, "[a->b] i: REQ:title 01234")
}

@Test
public func testExplicitNaturalStructuredIgnoreRequired() {
    let m = sampleMsg("{\"title\":\"x\",\"start\":\"y\"}")
    let c = Codec(1)
    let r = reqs(["title", "start"])
    @Expect(c.encodeRequired(m, MsgForm.Natural, r), c.encode(m, MsgForm.Natural))
    @Expect(c.encodeRequired(m, MsgForm.Structured, r), c.encode(m, MsgForm.Structured))
}

@Test
public func testCodecCostMatchesEstimateTokens() {
    let m = sampleMsg("{\"title\":\"x\",\"start\":\"y\"}")
    let c = Codec(10)
    let r = reqs(["title", "start"])
    @Expect(c.costRequired(m, MsgForm.Summary, r),
        estimateTokens(c.encodeRequired(m, MsgForm.Summary, r)))
    @Expect(c.costRequired(m, MsgForm.Natural, r),
        estimateTokens(c.encodeRequired(m, MsgForm.Natural, r)))
    @Expect(c.costRequired(m, MsgForm.Structured, r),
        estimateTokens(c.encodeRequired(m, MsgForm.Structured, r)))
}

// ---------------------------------------------------------------------------
// auto: cheapest form that keeps the contract
// ---------------------------------------------------------------------------

func longPayload(): String {
    var s = "{\"title\":\"quarterly report for the board meeting and the annual review\","
    s += "\"start\":\"2026-11-27T09:00:00\",\"notes\":\""
    var i: Int64 = 0
    while (i < 12) {
        s += "padding text for the payload "
        i += 1
    }
    s += "\"}"
    return s
}

@Test
public func testAutoChoosesSummaryWhenCheaper() {
    let c = Codec(20)
    let m = sampleMsg(longPayload())
    let choice = c.chooseRequired(m, reqs(["title", "start"]))
    @Expect(msgFormLabel(choice.form), "summary")
    @Expect(choice.cost < c.costRequired(m, MsgForm.Structured, reqs(["title", "start"])), true)
}

@Test
public func testAutoChoosesStructuredWhenSummaryCostlier() {
    // With a budget this large the summary keeps the whole payload, so its
    // prose prefix is pure overhead and the structured form wins.
    let c = Codec(100000)
    let m = sampleMsg(longPayload())
    let choice = c.chooseRequired(m, reqs(["title", "start"]))
    @Expect(msgFormLabel(choice.form), "structured")
}

@Test
public func testAutoRenderedContainsEveryRequired() {
    let c = Codec(1)
    let m = sampleMsg(longPayload())
    let r = reqs(["title", "start"])
    let choice = c.chooseRequired(m, r)
    var all = true
    for (name in r) {
        if (!choice.rendered.contains(name)) {
            all = false
        }
    }
    @Expect(all, true)
}

@Test
public func testAutoEmptyRequiredAvoidsTruncation() {
    let c = Codec(1)
    let m = sampleMsg(longPayload())
    let choice = c.chooseRequired(m, noReqs())
    @Expect(msgFormLabel(choice.form) != "summary", true)
}

@Test
public func testAutoTiePrefersStructured() {
    let costs = ArrayList<Int64>()
    costs.add(10)
    costs.add(10)
    costs.add(10)
    let eligible = ArrayList<Bool>()
    eligible.add(true)
    eligible.add(true)
    eligible.add(true)
    @Expect(pickCheapest(costs, eligible), 0)
}

@Test
public func testAutoUnsatisfiableFallsBackToStructured() {
    // `start` is required but absent from the payload: no form can satisfy the
    // contract, so auto must pick the cheaper lossless form rather than
    // truncating further.
    let c = Codec(1)
    let m = sampleMsg("{\"title\":\"only title here\"}")
    let choice = c.chooseRequired(m, reqs(["title", "start"]))
    @Expect(msgFormLabel(choice.form), "structured")
}

// ---------------------------------------------------------------------------
// codec3: budget-aware rendering (docs/21)
// ---------------------------------------------------------------------------

@Test
public func testCodec3PrefersLosslessWhenItFits() {
    let c = Codec(40)
    let m = sampleMsg(longPayload())
    let r = reqs(["title", "start"])
    let choice = c.chooseWithin(m, r, 1000)
    @Expect(msgFormLabel(choice.form), "structured")
    @Expect(choice.cost <= 1000, true)
}

@Test
public func testCodec3TruncatesToFitTightBudget() {
    let c = Codec(40)
    let m = sampleMsg(longPayload())
    let r = reqs(["title", "start"])
    let lossless = c.chooseLossless(m, r)
    let choice = c.chooseWithin(m, r, 12)
    @Expect(msgFormLabel(choice.form), "summary")
    @Expect(choice.cost <= 12, true)
    @Expect(choice.cost <= lossless.cost, true)
}

@Test
public func testCodec3KeepsRequiredNamesUnderTightBudget() {
    let c = Codec(40)
    let m = sampleMsg(longPayload())
    let choice = c.chooseWithin(m, reqs(["title", "start"]), 12)
    @Expect(choice.rendered.contains("title"), true)
    @Expect(choice.rendered.contains("start"), true)
}

@Test
public func testCodec3UnknownBudgetFallsBackToLossless() {
    let c = Codec(40)
    let m = sampleMsg(longPayload())
    let choice = c.chooseWithin(m, reqs(["title", "start"]), 0)
    @Expect(msgFormLabel(choice.form), "structured")
}

@Test
public func testCodec3LineParsesAndRejectsBadInput() {
    let ok = codec3Line("codec3|auto|40|p|e|i|title|100|{\"title\":\"x\"}")
    @Expect(ok.split("\t").size, 3)
    let bad = codec3Line("codec3|auto|40|p|e|i|title|notanumber|payload")
    @Expect(bad.startsWith("error"), true)
    let short = codec3Line("codec3|auto|40|p|e|i|title|100")
    @Expect(short.startsWith("error"), true)
}

// ---------------------------------------------------------------------------
// auto_lossless: never truncate, for hops consumed by a language model
// ---------------------------------------------------------------------------

@Test
public func testLosslessNeverPicksSummary() {
    let c = Codec(20)
    let m = sampleMsg(longPayload())
    let choice = c.chooseLossless(m, reqs(["title", "start"]))
    @Expect(msgFormLabel(choice.form) != "summary", true)
}

@Test
public func testLosslessPicksCheapestOfLosslessForms() {
    let c = Codec(20)
    let m = sampleMsg(longPayload())
    let r = reqs(["title", "start"])
    let choice = c.chooseLossless(m, r)
    let structured = c.costRequired(m, MsgForm.Structured, r)
    let natural = c.costRequired(m, MsgForm.Natural, r)
    var best = natural
    if (structured < natural) {
        best = structured
    }
    @Expect(choice.cost, best)
}

@Test
public func testLosslessStillKeepsEveryRequiredName() {
    let c = Codec(1)
    let m = sampleMsg(longPayload())
    let r = reqs(["title", "start"])
    let choice = c.chooseLossless(m, r)
    var all = true
    for (name in r) {
        if (!choice.rendered.contains(name)) {
            all = false
        }
    }
    @Expect(all, true)
}

@Test
public func testLosslessWithEmptyRequiredStillLossless() {
    let c = Codec(5)
    let m = sampleMsg(longPayload())
    let choice = c.chooseLossless(m, noReqs())
    @Expect(msgFormLabel(choice.form) != "summary", true)
}

@Test
public func testCodec2LineAutoLosslessReturnsConcreteForm() {
    let out = codec2Line("codec2|auto_lossless|20|p|e|i|title|{\"title\":\"x\"}")
    let parts = out.split("\t")
    @Expect(parts.size, 3)
    @Expect(parts[2] != "summary", true)
    @Expect(parts[2] != "auto_lossless", true)
}

// ---------------------------------------------------------------------------
// Wire protocol
// ---------------------------------------------------------------------------

@Test
public func testCodec2LineReturnsThreeFieldsAndChosenForm() {
    let out = codec2Line(
        "codec2|summary|40|planner|executor|instruction|title,start|{\"title\":\"x\",\"start\":\"y\"}")
    let parts = out.split("\t")
    @Expect(parts.size, 3)
    @Expect(parts[1], estimateTokens(parts[0]).toString())
    @Expect(parts[2], "summary")
}

@Test
public func testCodec2LineEmptyReqMatchesLegacy() {
    let a = codec2Line("codec2|summary|40|p|e|i|-|payload here")
    let b = codecLine("codec|summary|40|p|e|i|payload here")
    let ap = a.split("\t")
    let bp = b.split("\t")
    @Expect(ap[0], bp[0])
    @Expect(ap[1], bp[1])
}

@Test
public func testCodec2LinePayloadWithPipeRoundTrips() {
    let out = codec2Line("codec2|structured|40|p|e|i|-|a|b|c")
    let parts = out.split("\t")
    @Expect(parts[0], "p|e|i|a|b|c")
}

@Test
public func testCodec2LineClampsBudgetBelowOne() {
    let a = codec2Line("codec2|summary|0|p|e|i|-|payload")
    let b = codec2Line("codec2|summary|1|p|e|i|-|payload")
    @Expect(a, b)
}

@Test
public func testCodec2LineRejectsUnknownForm() {
    let out = codec2Line("codec2|weird|40|p|e|i|-|payload")
    @Expect(out.split("\t")[0], "error")
}

@Test
public func testLegacyCodecLineStillTwoFields() {
    let out = codecLine("codec|summary|40|p|e|i|payload")
    @Expect(out.split("\t").size, 2)
}

@Test
public func testCodec2LineAutoNeverReturnsAuto() {
    let out = codec2Line("codec2|auto|40|p|e|i|title|{\"title\":\"x\"}")
    let parts = out.split("\t")
    @Expect(parts.size, 3)
    @Expect(parts[2] != "auto", true)
}
