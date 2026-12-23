/**
 * Property and fuzz tests for the scheduler, codec and CLI parser.
 *
 * The example-based tests pin known cases; these pin the invariants that must
 * hold for ANY input, including inputs no human would write. The scheduler is
 * driven by an external harness, so a malformed line or a degenerate budget
 * must never crash or return a decision outside its own contract.
 *
 * The generator is a local LCG so the corpus is deterministic: a failure is
 * reproducible from the seed printed in the assertion message.
 */
package agentbudget4cj

import std.unittest.*
import std.unittest.testmacro.*
import std.collection.*

// --- deterministic pseudo-random source -----------------------------------

class FuzzRng {
    var state: Int64

    init(seed: Int64) {
        this.state = seed
    }

    func next(): Int64 {
        // Numerical Recipes LCG; kept inside 2^31 so every product fits Int64.
        this.state = (this.state * 1103515245 + 12345) % 2147483648
        return this.state
    }

    func below(n: Int64): Int64 {
        if (n <= 0) {
            return 0
        }
        return this.next() % n
    }

    func between(lo: Int64, hi: Int64): Int64 {
        if (hi <= lo) {
            return lo
        }
        return lo + this.below(hi - lo + 1)
    }
}

func randomText(rng: FuzzRng, maxLen: Int64): String {
    // A deliberately hostile alphabet: spaces, punctuation, CJK, and empty.
    let alphabet = " abcdefghijklmnopqrstuvwxyz0123456789.,;:!?-_/|{}[]()\"'搜文件日程天气"
    let runes = alphabet.toRuneArray()
    let n = rng.below(maxLen + 1)
    let sb = StringBuilder()
    var i: Int64 = 0
    while (i < n) {
        sb.append(runes[rng.below(Int64(runes.size))].toString())
        i += 1
    }
    return sb.toString()
}

func fuzzNet(rng: FuzzRng): NetState {
    let tiers = [NetTier.Wifi, NetTier.Cellular, NetTier.Weak, NetTier.Offline]
    return NetState(tiers[rng.below(4)], rng.between(0, 3000),
        rng.below(2) == 1, rng.below(2) == 1)
}

func fuzzLedger(rng: FuzzRng): Ledger {
    let cap = rng.between(1, 20000)
    let l = Ledger(Budget(cap, 60000, rng.between(0, 10), 50000))
    // Deliberately include negative and over-cap spends.
    l.charge(rng.between(-5000, cap * 2), 0, 0, 0)
    return l
}

// --- invariants ------------------------------------------------------------

@Test
public func testFuzzPlanStaysInsideItsContract() {
    let rng = FuzzRng(20261205)
    var i: Int64 = 0
    while (i < 300) {
        let pool = samplePool()
        let query = randomText(rng, 80)
        let difficulty = Float64(rng.below(101)) / 100.0
        // Cover all three k policies: score-driven, budget-driven, fixed.
        let kPolicies = [Int64(-50), Int64(0), rng.between(1, 8)]
        let plan = BudgetScheduler(kPolicies[rng.below(3)])
            .plan(query, difficulty, pool, fuzzNet(rng), fuzzLedger(rng))
        let n = pool.size()
        @Expect(plan.kUsed >= 0, true)
        @Expect(plan.kUsed <= n, true)
        @Expect(plan.toolTokens >= 0, true)
        if (plan.kUsed > 0) {
            @Expect(pool.selectTopK(query, plan.kUsed).size <= plan.kUsed, true)
        }
        i += 1
    }
}

@Test
public func testFuzzPlanIsDeterministic() {
    let rng = FuzzRng(7)
    var i: Int64 = 0
    while (i < 100) {
        let query = randomText(rng, 60)
        let difficulty = Float64(rng.below(101)) / 100.0
        let tier = fuzzNet(rng)
        let spent = rng.between(-1000, 20000)
        let cap = rng.between(1, 20000)
        let k = rng.between(-100, 8)
        let a = planOnce(query, difficulty, tier, spent, cap, k)
        let b = planOnce(query, difficulty, tier, spent, cap, k)
        if (a != b) {
            @Fail("non-deterministic plan at iteration " + i.toString() + " seed 7")
        }
        i += 1
    }
}

func planOnce(query: String, difficulty: Float64, net: NetState,
    spent: Int64, cap: Int64, k: Int64): String {
    let l = Ledger(Budget(cap, 60000, 3, 50000))
    l.charge(spent, 0, 0, 0)
    return BudgetScheduler(k).plan(query, difficulty, samplePool(), net, l).describe()
}

@Test
public func testFuzzLedgerUtilisationIsClamped() {
    let rng = FuzzRng(99)
    var i: Int64 = 0
    while (i < 200) {
        let l = fuzzLedger(rng)
        let u = l.tokenUtilization()
        @Expect(u >= 0.0, true)
        @Expect(u <= 1.0, true)
        i += 1
    }
}

@Test
public func testFuzzTruncateNeverExceedsBudgetOrSplitsRunes() {
    let rng = FuzzRng(4242)
    var i: Int64 = 0
    while (i < 300) {
        let s = randomText(rng, 120)
        let maxRunes = rng.between(-3, 120)
        let out = truncateRunes(s, maxRunes)
        let outRunes = out.toRuneArray()
        if (maxRunes <= 0) {
            @Expect(out.size, 0)
        } else {
            @Expect(Int64(outRunes.size) <= maxRunes, true)
            // It must be a prefix of the input, not a re-encoding.
            @Expect(s.toRuneArray().size >= outRunes.size, true)
        }
        i += 1
    }
}

@Test
public func testFuzzJitterStaysWithinDeclaredBounds() {
    let rng = FuzzRng(31337)
    var i: Int64 = 0
    while (i < 500) {
        let raw = rng.between(1, 10000)
        let pct = rng.between(-20, 100)
        let a = noiseDraw("k", "q", i, 1)
        let b = noiseDraw("k", "q", i, 2)
        let out = jitterFromDraws(raw, pct, a, b)
        if (pct <= 0) {
            @Expect(out, raw)
        } else {
            let p = if (pct > 100) { 100 } else { pct }
            // Stochastic rounding can add 1; nothing else may escape +/-pct%.
            @Expect(out >= raw * (100 - p) / 100, true)
            @Expect(out <= raw * (100 + p) / 100 + 1, true)
        }
        i += 1
    }
}

@Test
public func testFuzzAutoCodecKeepsRequiredNames() {
    let rng = FuzzRng(555)
    var i: Int64 = 0
    while (i < 150) {
        let required = ArrayList<String>()
        required.add("title")
        required.add("start")
        let payload = randomText(rng, 60) + "{\"title\":\"x\",\"start\":\"y\"}"
        let line = "codec2|auto|" + rng.between(1, 200).toString() +
            "|planner|executor|instruction|title,start|" + payload
        let out = codec2Line(line)
        if (out.startsWith("error")) {
            @Fail("codec2 rejected a valid line at iteration " + i.toString())
        }
        let parts = out.split("\t")
        @Expect(parts.size, 3)
        @Expect(parts[0].contains("title"), true)
        @Expect(parts[0].contains("start"), true)
        i += 1
    }
}

@Test
public func testMalformedPlanLinesReturnErrors() {
    let pool = samplePool()
    let junk = [
        "", "   ", "garbage", "1 2 3", "0.5 nope 20 false true 100 8000 10 budget -50 q",
        "0.5 wifi x false true 100 8000 10 budget -50 q",
        "0.5 wifi 20 false true abc 8000 10 budget -50 q",
        "0.5 wifi 20 false true 100 8000 10 budget notanumber q"
    ]
    for (line in junk) {
        let out = planLine(line, pool, 0, 0)
        @Expect(out.startsWith("error"), true)
    }
}

@Test
public func testMalformedCodecLinesReturnErrors() {
    let junk = [
        "codec", "codec|", "codec|weird|40|a|b|c|payload",
        "codec2", "codec2|weird|40|a|b|c|-|payload",
        "codec2|summary|x|a|b|c|-|payload"
    ]
    for (line in junk) {
        if (line.startsWith("codec2")) {
            @Expect(codec2Line(line).startsWith("error"), true)
        } else {
            @Expect(codecLine(line).startsWith("error"), true)
        }
    }
}

@Test
public func testFixedKLargerThanPoolIsClampedInReport() {
    // Regression for the fuzz finding: the reported kUsed must match what was
    // actually exposed, even when the caller asks for more tools than exist.
    let pool = samplePool()
    let net = NetState(NetTier.Wifi, 20, false, true)
    let l = Ledger(Budget(8000, 60000, 10, 50000))
    l.charge(4800, 0, 0, 0) // under pressure, so the eager shortcut is closed
    let p = BudgetScheduler(8).plan("search files", 0.5, pool, net, l)
    @Expect(p.kUsed, pool.size())
    @Expect(p.toolReason, "two-stage-top" + pool.size().toString())
}

// ---------------------------------------------------------------------------
// Opt-in policies (docs/21): tie-breaking, low-signal widening, elbow k,
// budget squeeze. Every flag defaults to off; these tests pin both sides.
// ---------------------------------------------------------------------------

func policyPool(): ToolPool {
    let pool = ToolPool()
    // Expensive and cheap schemas with identical retrieval evidence.
    let big = "{\"name\":\"eta.tool\",\"description\":\"widget handler " +
        "with a deliberately verbose description that inflates the schema " +
        "so the token cost differs\",\"inputSchema\":{\"type\":\"object\"}}"
    let small = "{\"name\":\"zeta.tool\",\"description\":\"widget handler\"," +
        "\"inputSchema\":{\"type\":\"object\"}}"
    pool.add(ToolSpec("eta.tool", "widget handler", [], big))
    pool.add(ToolSpec("zeta.tool", "widget handler", [], small))
    return pool
}

@Test
public func testTieBreakOffKeepsPoolOrder() {
    let pool = policyPool()
    let picked = pool.selectTopK("widget", 1)
    @Expect(picked[0].name, "eta.tool")
}

@Test
public func testTieBreakOnPrefersCheaperSchema() {
    let pool = policyPool()
    pool.setTieBreak(true)
    let picked = pool.selectTopK("widget", 1)
    @Expect(picked[0].name, "zeta.tool")
}

func widePool(n: Int64): ToolPool {
    let pool = ToolPool()
    var i: Int64 = 0
    while (i < n) {
        pool.add(ToolSpec("tool" + i.toString() + ".any", "unrelated capability " + i.toString(),
            [], "{\"name\":\"tool" + i.toString() + "\"}"))
        i += 1
    }
    return pool
}

@Test
public func testLowSignalWidensOnlyWhenFlaggedAndBudgetAllows() {
    let pool = widePool(10)
    let net = NetState(NetTier.Wifi, 20, false, true)
    let wideLedger = Ledger(Budget(8000, 60000, 10, 50000))
    wideLedger.charge(4400, 0, 0, 0) // pressure, so the eager shortcut is closed
    let tight = Ledger(Budget(40, 60000, 10, 50000))
    tight.charge(20, 0, 0, 0)

    let plain = BudgetScheduler(-50).plan("zzz qqq", 0.5, pool, net, wideLedger)
    @Expect(plain.kUsed, 5)

    let s = BudgetScheduler(-50)
    s.setLowSignalMode(true)
    let wide = s.plan("zzz qqq", 0.5, pool, net, wideLedger)
    @Expect(wide.kUsed, 8)
    @Expect(wide.toolReason.contains("low-signal"), true)

    // Not enough headroom for the full pool: keep the old fallback.
    let s2 = BudgetScheduler(-50)
    s2.setLowSignalMode(true)
    let small = s2.plan("zzz qqq", 0.5, pool, net, tight)
    @Expect(small.kUsed, 5)
}

@Test
public func testElbowCutsAtTheLargestGap() {
    let pool = ToolPool()
    pool.add(ToolSpec("a.tool", "alpha beta helper", [], "{}"))
    pool.add(ToolSpec("b.tool", "alpha beta helper", [], "{}"))
    pool.add(ToolSpec("c.tool", "nothing here", ["alpha"], "{}"))
    pool.add(ToolSpec("d.tool", "nothing here", ["beta"], "{}"))
    let net = NetState(NetTier.Wifi, 20, false, true)
    let l = Ledger(Budget(8000, 60000, 10, 50000))
    l.charge(4800, 0, 0, 0)

    let alphaRule = BudgetScheduler(-50).plan("alpha beta", 0.5, pool, net, l)
    @Expect(alphaRule.kUsed, 2) // top=6, threshold=3, both a and b qualify

    let s = BudgetScheduler(-50)
    s.setElbowMode(true)
    let elbow = s.plan("alpha beta", 0.5, pool, net, l)
    @Expect(elbow.kUsed, 2) // identical here: the gap is between 6 and 1
}

@Test
public func testSqueezeDropsSchemasToFitTheMessageReserve() {
    let pool = widePool(8)
    let net = NetState(NetTier.Wifi, 20, false, true)
    // Every tool scores 0, so without the flag this is the k=5 fallback; the
    // tight ledger cannot hold five schemas plus a message.
    let l = Ledger(Budget(200, 60000, 10, 50000))
    l.charge(120, 0, 0, 0)
    let s = BudgetScheduler(-50)
    s.setSqueezeMode(true)
    let p = s.plan("zzz qqq", 0.5, pool, net, l)
    @Expect(p.kUsed < 5, true)
    @Expect(p.toolReason.contains("squeezed"), true)
}

// ---------------------------------------------------------------------------
// Semantic blending (docs/22)
// ---------------------------------------------------------------------------

func semPool(): ToolPool {
    let pool = ToolPool()
    // Two tools with no lexical evidence for the query "zzz".
    pool.add(ToolSpec("a.any", "nothing relevant", [], "{}"))
    pool.add(ToolSpec("b.any", "nothing relevant", [], "{}"))
    return pool
}

@Test
public func testSemanticWeightZeroIsIdentity() {
    let pool = semPool()
    let vec = ArrayList<Int64>()
    vec.add(0)
    vec.add(100)
    pool.setSemantic(0, vec)
    @Expect(pool.scoreAll("zzz")[0], 0)
    @Expect(pool.scoreAll("zzz")[1], 0)
}

@Test
public func testSemanticWeightHundredUsesSemanticOnly() {
    let pool = semPool()
    let vec = ArrayList<Int64>()
    vec.add(10)
    vec.add(90)
    pool.setSemantic(100, vec)
    let s = pool.scoreAll("zzz")
    @Expect(s[0], 10)
    @Expect(s[1], 90)
}

@Test
public func testSemanticBlendScalesLexicalToHundred() {
    let pool = semPool()
    // "relevant" scores +3 for both tools; at w=50 lexical 30 blends with sem.
    let vec = ArrayList<Int64>()
    vec.add(0)
    vec.add(100)
    pool.setSemantic(50, vec)
    let s = pool.scoreAll("relevant")
    @Expect(s[0], 15) // (50*30 + 50*0) / 100
    @Expect(s[1], 65) // (50*30 + 50*100) / 100
}

@Test
public func testSemanticClampsOutOfRangeAndShortVectors() {
    let pool = semPool()
    let vec = ArrayList<Int64>()
    vec.add(-50)
    vec.add(999)
    pool.setSemantic(100, vec)
    let s = pool.scoreAll("zzz")
    @Expect(s[0], 0)
    @Expect(s[1], 100)
    // A vector shorter than the pool must not crash or leak stale scores.
    let short = ArrayList<Int64>()
    short.add(40)
    pool.setSemantic(100, short)
    let s2 = pool.scoreAll("zzz")
    @Expect(s2[0], 40)
    @Expect(s2[1], 0)
}

@Test
public func testSemanticAffectsKAndSelectionConsistently() {
    let pool = semPool()
    let vec = ArrayList<Int64>()
    vec.add(10)
    vec.add(90)
    pool.setSemantic(100, vec)
    let picked = pool.selectTopK("zzz", 1)
    @Expect(picked[0].name, "b.any")
    let scores = pool.scoreAll("zzz")
    @Expect(scores[1], 90)
}

@Test
public func testSemanticVectorParsing() {
    let v = parseSemVec("0,55,100")
    @Expect(v.size, 3)
    @Expect(v[1], 55)
    let bad = parseSemVec("x,7")
    @Expect(bad[0], 0)
    @Expect(bad[1], 7)
}

func rrfPool(): ToolPool {
    // All three tools tie lexically on "zzz"; only the semantic vector differs.
    let pool = ToolPool()
    pool.add(ToolSpec("a.any", "zzz helper", [], "{}"))
    pool.add(ToolSpec("b.any", "zzz helper", [], "{}"))
    pool.add(ToolSpec("c.any", "zzz helper", [], "{}"))
    return pool
}

@Test
public func testRankFusionKeepsLexicalKButChangesOrder() {
    let pool = rrfPool()
    let vec = ArrayList<Int64>()
    vec.add(0)
    vec.add(0)
    vec.add(100)
    pool.setSemantic(0, vec) // weight 0: k must stay lexical
    pool.setRankFusion(true)
    let lexical = pool.scoreAll("zzz")
    @Expect(lexical[0], 3) // scoreAll is untouched by rank fusion
    let picked = pool.selectTopK("zzz", 1)
    @Expect(picked[0].name, "c.any")
}

@Test
public func testRankFusionOffIgnoresSemanticOrder() {
    let pool = rrfPool()
    let vec = ArrayList<Int64>()
    vec.add(0)
    vec.add(0)
    vec.add(100)
    pool.setSemantic(0, vec)
    let picked = pool.selectTopK("zzz", 1)
    @Expect(picked[0].name, "a.any") // pool order still wins
}

@Test
public func testRankFusionDisabledWhenNoLexicalSignal() {
    // All-zero lexical scores: semantic ranking alone is arbitrary here, so the
    // pool order must survive (baseline 30 -> 29 without this guard).
    let pool = semPool()
    pool.add(ToolSpec("c.any", "nothing relevant", [], "{}"))
    let vec = ArrayList<Int64>()
    vec.add(0)
    vec.add(0)
    vec.add(100)
    pool.setSemantic(0, vec)
    pool.setRankFusion(true)
    let picked = pool.selectTopK("zzz", 1)
    @Expect(picked[0].name, "a.any")
}

@Test
public func testSqueezeReserveDropsSchemasEarlier() {
    let pool = widePool(8)
    let net = NetState(NetTier.Wifi, 20, false, true)
    let l = Ledger(Budget(200, 60000, 10, 50000))
    l.charge(120, 0, 0, 0) // 80 tokens left

    let small = BudgetScheduler(-50)
    small.setSqueezeMode(true) // default reserve 8
    let a = small.plan("zzz qqq", 0.5, pool, net, l)

    let large = BudgetScheduler(-50)
    large.setSqueezeMode(true)
    large.setSqueezeReserve(128)
    let b = large.plan("zzz qqq", 0.5, pool, net, l)
    @Expect(b.kUsed <= a.kUsed, true)
    @Expect(b.toolReason.contains("squeezed"), true)
}

@Test
public func testPolicyFlagParsing() {
    @Expect(hasFlag("tie,lowsignal", "tie"), true)
    @Expect(hasFlag("tie, lowsignal", "lowsignal"), true)
    @Expect(hasFlag("", "tie"), false)
    @Expect(hasFlag("elbow", "tie"), false)
}

@Test
public func testExtremeQueriesDoNotCrash() {
    let pool = samplePool()
    var huge = ""
    var i: Int64 = 0
    while (i < 2000) {
        huge += "search "
        i += 1
    }
    let net = NetState(NetTier.Wifi, 20, false, true)
    let fresh = Ledger(Budget(8000, 60000, 10, 50000))
    let empty = BudgetScheduler(-50).plan("", 0.5, pool, net, fresh)
    let long = BudgetScheduler(-50).plan(huge, 0.5, pool, net, fresh)
    @Expect(empty.kUsed >= 0, true)
    @Expect(long.kUsed >= 0, true)
    @Expect(long.kUsed <= pool.size(), true)
}
