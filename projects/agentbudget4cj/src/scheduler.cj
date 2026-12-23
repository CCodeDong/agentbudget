/**
 * The joint scheduler: the core artifact of this project.
 *
 * Existing work decides tool injection, message representation and on-device
 * vs cloud placement *separately*. Here all three are decided together against
 * one explicit budget, which is the claim this code has to earn.
 */
package agentbudget4cj

import std.collection.*

/** Everything a scheduler decided for one step, plus why. */
public struct StepPlan {
    public let toolContext: String
    public let toolTokens: Int64
    public let toolReason: String
    /**
     * How many tools expose a full schema this step.
     *
     * Reported explicitly rather than inferred from `toolReason` so an external
     * driver can observe what an adaptive policy actually chose -- the whole
     * point of adaptive k is that the choice varies, and a string that has to be
     * parsed is a poor interface for a quantity under study.
     * 0 means every tool was injected (the eager path).
     */
    public let kUsed: Int64
    public let msgForm: MsgForm
    public let route: RouteDecision

    public init(
        toolContext: String,
        toolTokens: Int64,
        toolReason: String,
        kUsed: Int64,
        msgForm: MsgForm,
        route: RouteDecision
    ) {
        this.toolContext = toolContext
        this.toolTokens = toolTokens
        this.toolReason = toolReason
        this.kUsed = kUsed
        this.msgForm = msgForm
        this.route = route
    }

    /** One-line audit record, suitable for experiment logs. */
    public func describe(): String {
        return "tools=" + this.toolReason + " k=" + this.kUsed.toString() +
            " tokens=" + this.toolTokens.toString() +
            " msg=" + msgFormLabel(this.msgForm) + " route=" + this.route.label() +
            " (" + this.route.reason + ")"
    }
}

public func msgFormLabel(f: MsgForm): String {
    match (f) {
        case Natural => "natural"
        case Summary => "summary"
        case Structured => "structured"
    }
}

/** Pluggable scheduling policy. */
public interface Scheduler {
    func name(): String
    func plan(query: String, difficulty: Float64, pool: ToolPool, net: NetState, ledger: Ledger): StepPlan
}

/**
 * Baseline `S1`: the eager, MCP-default behaviour.
 *
 * Every tool's full schema is injected every step, messages are natural
 * language, and the cloud is preferred whenever it is reachable. This is the
 * straw man the project measures against, kept honest and unoptimised.
 */
public class EagerScheduler <: Scheduler {
    public init() {}

    public func name(): String {
        return "eager-mcp-default"
    }

    public func plan(query: String, difficulty: Float64, pool: ToolPool, net: NetState, ledger: Ledger): StepPlan {
        let ctx = pool.eagerSchemas()
        var target = RouteTarget.OnDevice
        var reason = "network " + net.label() + " unusable"
        if (net.cloudViable() && ledger.cloudCallsLeft() > 0) {
            target = RouteTarget.Cloud
            reason = "cloud preferred"
        }
        return StepPlan(ctx, estimateTokens(ctx), "eager-all", pool.size(), MsgForm.Natural,
            RouteDecision(target, reason))
    }
}

/**
 * The budget-aware joint scheduler.
 *
 * Degradation order is deliberate and follows the measured cost structure:
 * message representation is the cheapest to compress with the least task risk,
 * then tool schemas, then placement.
 *
 * `stagedK <= 0` selects ADAPTIVE top-k. The k sweep showed that a fixed k is
 * suboptimal in a way the scheduler can actually see: k must be large enough to
 * keep the correct tool in the injected set, but every extra schema is context
 * spent whether or not it is used. Making k a function of the remaining budget
 * is what turns "jointly decide" from a claim into a measurement.
 */
public class BudgetScheduler <: Scheduler {
    private let stagedK: Int64

    // Token-estimate error injection for the error-propagation study. Zero
    // keeps the shipped behaviour. Deliberately scoped to the two places where
    // the scheduler's own decision consumes the estimate; the reported
    // `toolTokens` and the codec costs stay unperturbed so cost metrics remain
    // comparable with the earlier experiments.
    private var tokenNoisePct: Int64 = 0
    private var tokenNoiseSeed: Int64 = 0

    public init(stagedK: Int64) {
        this.stagedK = stagedK
    }

    // Opt-in policy flags (main.cj `policy` verb). All default to false so the
    // historical behaviour, and every recorded result, stays byte-identical.
    private var lowSignalMode: Bool = false
    private var elbowMode: Bool = false
    private var squeezeMode: Bool = false
    // Tokens reserved for the inter-agent message when deciding how many
    // schemas fit. The historical 8 is a lower bound; tighter budgets need a
    // real reserve (docs/23).
    private var squeezeReserve: Int64 = 8
    // Per-plan observations, exposed through the plan reason.
    private var lastLowSignal: Bool = false
    private var lastSqueezed: Bool = false

    public func setLowSignalMode(on: Bool): Unit {
        this.lowSignalMode = on
    }

    public func setElbowMode(on: Bool): Unit {
        this.elbowMode = on
    }

    public func setSqueezeMode(on: Bool): Unit {
        this.squeezeMode = on
    }

    public func setSqueezeReserve(n: Int64): Unit {
        var r = n
        if (r < 8) {
            r = 8
        }
        this.squeezeReserve = r
    }

    public func setTokenNoise(pct: Int64, seed: Int64): Unit {
        var p = pct
        if (p < 0) {
            p = 0
        }
        if (p > 100) {
            p = 100
        }
        this.tokenNoisePct = p
        this.tokenNoiseSeed = seed
    }

    public func getTokenNoisePct(): Int64 {
        return this.tokenNoisePct
    }

    /**
     * Token estimate as the *decision* sees it.
     *
     * Keyed on the text and the query so that the eager gate and adaptive k use
     * the same error for the same context within one plan call -- otherwise
     * the scheduler could contradict itself.
     */
    private func estimateForDecision(s: String, query: String): Int64 {
        let base = estimateTokens(s)
        if (this.tokenNoisePct <= 0 || base <= 0) {
            return base
        }
        return jitter(s, query, this.tokenNoiseSeed, 21, 22, base, this.tokenNoisePct)
    }

    public func name(): String {
        return "budget-joint"
    }

    /**
     * Choose k from the budget actually available, using the pool's own
     * measured average schema cost rather than an assumed constant.
     *
     * At most half the remaining headroom is spent on full schemas; the rest is
     * left for the model's reasoning and reply, which the experiments showed is
     * the binding constraint once the context is compressed.
     */
    private func adaptiveK(pool: ToolPool, tokensLeft: Int64, query: String): Int64 {
        let n = pool.size()
        if (n <= 0) {
            return 0
        }
        let avg = this.estimateForDecision(pool.eagerSchemas(), query) / n
        if (avg <= 0) {
            return 1
        }
        var k = (tokensLeft / 2) / avg
        if (k < 1) {
            k = 1
        }
        // Beyond roughly eight tools the retrieval gain flattens while the cost
        // keeps rising, so the cap is a domain bound rather than a budget one.
        if (k > 8) {
            k = 8
        }
        if (k > n) {
            k = n
        }
        return k
    }

    /**
     * Choose k from the SHAPE of the retrieval score distribution.
     *
     * Include every tool whose score reaches `alphaPct` percent of the top
     * score. This is the signal the budget-driven rule lacked: when one tool
     * dominates the scores the choice is unambiguous and a small k is safe; when
     * several tools score alike the query is ambiguous, and a larger k is needed
     * to keep the correct tool inside the injected set.
     *
     * `alphaPct` is a parameter rather than a constant because it is an
     * uncalibrated hyper-parameter, and a claim that rests on one hand-picked
     * value is fragile. Encoding it in the policy selector keeps the protocol
     * unchanged.
     *
     * If no tool scores above zero there is no lexical signal at all and the
     * distribution carries no information, so a fixed value is used rather than
     * pretending to decide.
     */
    private func adaptiveKByScore(pool: ToolPool, query: String, alphaPct: Int64,
        tokensLeft: Int64): Int64 {
        let n = pool.size()
        if (n <= 0) {
            return 0
        }
        let scores = pool.scoreAll(query)
        if (scores.size == 0) {
            return 0
        }
        var top: Int64 = 0
        for (s in scores) {
            if (s > top) {
                top = s
            }
        }
        if (top <= 0) {
            // No lexical signal at all. The historical rule returns 5 and lets
            // pool order decide which five; that only worked because the gold
            // tools happen to be first in the current pool. With the policy
            // flag, inject as many as the remaining budget allows (capped at
            // the same 8 as every other path) so the choice stops depending on
            // declaration order.
            this.lastLowSignal = true
            if (this.lowSignalMode) {
                let eager = estimateTokens(pool.eagerSchemas())
                if (eager <= tokensLeft) {
                    var wide = n
                    if (wide > 8) {
                        wide = 8
                    }
                    return wide
                }
            }
            return 5
        }
        // Ceiling, not truncation. The previous hand-written form was
        // (top + 1) / 2, which rounds up; a truncating percentage would silently
        // change behaviour at the same nominal alpha and invalidate every
        // measurement taken with the earlier formula.
        var threshold = (top * alphaPct + 99) / 100
        if (threshold < 1) {
            threshold = 1
        }
        var k: Int64 = 0
        for (s in scores) {
            if (s >= threshold) {
                k += 1
            }
        }
        if (k < 1) {
            k = 1
        }
        if (k > 8) {
            k = 8
        }
        if (k > n) {
            k = n
        }
        return k
    }

    /**
     * k from the largest relative gap in the sorted scores.
     *
     * A fixed percentage of the top score is coarse when scores are small
     * integers: ceil(3/2) = 2 silently behaves very differently from
     * ceil(9/2) = 5. The elbow rule asks the distribution itself where the
     * natural cut is, and only accepts a gap that is both relatively large
     * (>= 1.5x) and absolutely visible (>= 2 points) to avoid jitter.
     */
    private func adaptiveKElbow(pool: ToolPool, query: String, alphaPct: Int64,
        tokensLeft: Int64): Int64 {
        let n = pool.size()
        if (n <= 0) {
            return 0
        }
        let scores = pool.scoreAll(query)
        if (scores.size == 0) {
            return 0
        }
        let sorted = ArrayList<Int64>()
        for (s in scores) {
            sorted.add(s)
        }
        // Insertion sort: n <= 15, so this is cheaper than any allocation.
        var i: Int64 = 1
        while (i < sorted.size) {
            let v = sorted[i]
            var j = i - 1
            while (j >= 0 && sorted[j] < v) {
                sorted[j + 1] = sorted[j]
                j -= 1
            }
            sorted[j + 1] = v
            i += 1
        }
        if (sorted[0] <= 0) {
            this.lastLowSignal = true
            if (this.lowSignalMode) {
                let eager = estimateTokens(pool.eagerSchemas())
                if (eager <= tokensLeft) {
                    var wide = n
                    if (wide > 8) {
                        wide = 8
                    }
                    return wide
                }
            }
            return 5
        }
        var bestCut: Int64 = 0
        var bestRatio: Float64 = 0.0
        var p: Int64 = 1
        while (p < sorted.size) {
            let lower = sorted[p]
            if (lower > 0) {
                let upper = sorted[p - 1]
                let drop = upper - lower
                let ratio = Float64(upper) / Float64(lower)
                if (drop >= 2 && ratio >= 1.5 && ratio > bestRatio) {
                    bestRatio = ratio
                    bestCut = p
                }
            }
            p += 1
        }
        if (bestCut == 0) {
            // No visible elbow: fall back to the alpha rule rather than pretend
            // the distribution has structure it does not have.
            return this.adaptiveKByScore(pool, query, alphaPct, tokensLeft)
        }
        var k = bestCut
        if (k > 8) {
            k = 8
        }
        if (k > n) {
            k = n
        }
        return k
    }

    public func plan(query: String, difficulty: Float64, pool: ToolPool, net: NetState, ledger: Ledger): StepPlan {
        let util = ledger.tokenUtilization()
        let tokensLeft = ledger.tokensLeft()
        this.lastLowSignal = false
        this.lastSqueezed = false

        // ---- 1. tool injection ----
        let eagerCtx = pool.eagerSchemas()
        let eagerTokens = this.estimateForDecision(eagerCtx, query)
        var toolContext = ""
        var toolReason = ""
        var kUsed: Int64 = 0
        if (util < 0.5 && eagerTokens * 3 <= tokensLeft) {
            toolContext = eagerCtx
            toolReason = "eager"
            kUsed = 0
        } else {
            var k = this.stagedK
            if (k == 0) {
                k = this.adaptiveK(pool, tokensLeft, query)
            } else if (k < 0) {
                // Negative k selects the score-driven policy, with |k| as the
                // threshold expressed in percent of the top score. Encoding the
                // hyper-parameter here keeps the wire protocol unchanged.
                var alphaPct = -k
                if (alphaPct < 1) {
                    alphaPct = 1
                }
                if (alphaPct > 100) {
                    alphaPct = 100
                }
                if (this.elbowMode) {
                    k = this.adaptiveKElbow(pool, query, alphaPct, tokensLeft)
                } else {
                    k = this.adaptiveKByScore(pool, query, alphaPct, tokensLeft)
                }
            }
            // A fixed k larger than the pool would otherwise be reported as if
            // that many schemas were exposed, while `stagedSchemas` silently
            // caps at the pool size. Found by the fuzz suite (k=8 on a 5-tool
            // pool); no recorded suite ever hit it, because they pair k=8 only
            // with the 15-tool pool.
            if (k > pool.size()) {
                k = pool.size()
            }
            kUsed = k
            toolContext = pool.stagedSchemas(query, k)
            // Joint check: the schemas actually injected must leave room for at
            // least a minimal inter-agent message. If they do not, give up
            // schemas rather than squeezing the message to nothing -- the
            // multi-turn experiments showed that truncating the message costs
            // more than exposing one fewer schema.
            if (this.squeezeMode && tokensLeft > 0) {
                var guard: Int64 = 0
                while (k > 1 && estimateTokens(toolContext) + this.squeezeReserve > tokensLeft && guard < 8) {
                    k -= 1
                    toolContext = pool.stagedSchemas(query, k)
                    this.lastSqueezed = true
                    guard += 1
                }
                kUsed = k
            }
            toolReason = "two-stage-top" + kUsed.toString()
            // The suffixes are diagnostics for the opt-in policies; appending
            // them on the historical path would change the reason string that
            // every recorded result carries.
            if (this.lastLowSignal && this.lowSignalMode) {
                toolReason += "-low-signal"
            }
            if (this.lastSqueezed && this.squeezeMode) {
                toolReason += "-squeezed"
            }
        }
        let toolTokens = estimateTokens(toolContext)

        // ---- 2. message representation ----
        var form = MsgForm.Natural
        if (util >= 0.6) {
            form = MsgForm.Structured
        } else if (util >= 0.3) {
            form = MsgForm.Summary
        }

        // ---- 3. placement across three tiers, under the same budget ----
        // Priority: cloud only for genuinely hard steps with headroom left;
        // otherwise fall to the edge node, which stays reachable on the LAN
        // even when the wide-area link is weak or down.
        var target = RouteTarget.OnDevice
        var routeReason = "no remote tier viable"
        if (net.cloudViable() && ledger.cloudCallsLeft() > 0 && difficulty >= 0.6 && util < 0.8) {
            target = RouteTarget.Cloud
            routeReason = "hard step, wide-area viable, headroom left"
        } else if (net.edgeViable()) {
            target = RouteTarget.Edge
            routeReason = "edge reachable on LAN"
            if (!net.cloudViable()) {
                routeReason = "wide-area " + net.label() + " unusable; LAN survives"
            }
        }

        return StepPlan(toolContext, toolTokens, toolReason, kUsed, form,
            RouteDecision(target, routeReason))
    }
}
