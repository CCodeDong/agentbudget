/**
 * Inter-agent message representation (research gap: communication cost).
 *
 * In a multi-agent system running on a *single* device, natural-language
 * messages pay the full token cost of prose while gaining none of the
 * generality that prose buys across heterogeneous systems. This module makes
 * the representation an explicit, measurable choice.
 */
package agentbudget4cj

import std.deriving.*
import std.collection.*

/** How an agent-to-agent message is rendered on the wire / in context. */
@Derive[Equatable, ToString]
public enum MsgForm {
    | Natural
    | Summary
    | Structured
}

/** A single directed message between two agents. */
public struct AgentMsg {
    public let from: String
    public let to: String
    public let intent: String
    public let payload: String

    public init(from: String, to: String, intent: String, payload: String) {
        this.from = from
        this.to = to
        this.intent = intent
        this.payload = payload
    }
}

/**
 * The outcome of picking a representation for one concrete message.
 *
 * `form` is the form actually rendered, which may differ from any hint the
 * scheduler produced: cost and payload length are only known once the message
 * exists, so this is where the cost comparison can be made honestly.
 */
public struct CodecChoice {
    public let rendered: String
    public let cost: Int64
    public let form: MsgForm

    public init(rendered: String, cost: Int64, form: MsgForm) {
        this.rendered = rendered
        this.cost = cost
        this.form = form
    }
}

func joinNames(names: ArrayList<String>): String {
    var s = ""
    for (n in names) {
        if (s.size > 0) {
            s += ","
        }
        s += n
    }
    return s
}

/**
 * Required parameter names that the truncating form would lose.
 *
 * A name is only "at risk" if the payload really contains it: injecting a name
 * the upstream agent never produced would hide a planner bug behind the codec
 * and make the verifier pass on data that does not exist.
 */
func atRiskRequired(payload: String, truncated: String, required: ArrayList<String>): ArrayList<String> {
    let out = ArrayList<String>()
    let seen = HashSet<String>()
    for (r in required) {
        if (payload.contains(r) && !truncated.contains(r) && !seen.contains(r)) {
            seen.add(r)
            out.add(r)
        }
    }
    return out
}

/**
 * Cheapest eligible candidate. `-1` means none is eligible.
 *
 * Strict `<` keeps the FIRST cheapest, so the caller controls tie-breaking by
 * ordering the candidates (lossless forms before the truncating one).
 */
func pickCheapest(costs: ArrayList<Int64>, eligible: ArrayList<Bool>): Int64 {
    var best: Int64 = -1
    var i: Int64 = 0
    while (i < costs.size) {
        if (eligible[i]) {
            if (best < 0 || costs[i] < costs[best]) {
                best = i
            }
        }
        i += 1
    }
    return best
}

/** Truncate to at most `maxRunes` characters, never splitting a character. */
public func truncateRunes(s: String, maxRunes: Int64): String {
    if (maxRunes <= 0) {
        return ""
    }
    let rs = s.toRuneArray()
    if (rs.size <= maxRunes) {
        return s
    }
    var out = ""
    var i: Int64 = 0
    while (i < maxRunes) {
        out += rs[i].toString()
        i += 1
    }
    return out
}

/**
 * Renders `AgentMsg` in one of three forms.
 *
 * `Structured` uses short field codes and a delimiter rather than prose, which
 * is the end of the spectrum we expect to win on cost -- at the risk of small
 * models failing to parse it. Quantifying that failure rate is a research
 * question, so the codec never silently falls back: the caller decides.
 */
public class Codec {
    private let summaryCharBudget: Int64

    public init(summaryCharBudget: Int64) {
        this.summaryCharBudget = summaryCharBudget
    }

    public func encode(m: AgentMsg, form: MsgForm): String {
        return this.encodeRequired(m, form, ArrayList<String>())
    }

    /**
     * Render with a required-argument contract.
     *
     * The Summary form truncates the payload, so a required name near the end
     * would disappear. When that happens the name is re-attached in a short
     * `REQ:` header. The header sits OUTSIDE the payload character budget --
     * `budget` has always meant "how many payload characters survive", and
     * keeping that meaning is what makes the earlier budget sweeps readable.
     *
     * Only names that are actually present in the payload are re-attached, and
     * only when truncation is about to lose them. With a large budget the
     * output is byte-identical to the legacy rendering, so cost comparisons
     * across the whole budget range stay honest.
     */
    public func encodeRequired(m: AgentMsg, form: MsgForm, required: ArrayList<String>): String {
        return this.encodeWithBudget(m, form, required, this.summaryCharBudget)
    }

    private func encodeWithBudget(m: AgentMsg, form: MsgForm, required: ArrayList<String>,
        budget: Int64): String {
        match (form) {
            case Natural =>
                "Agent " + m.from + " is sending the following " + m.intent +
                " to agent " + m.to + ": " + m.payload
            case Summary =>
                let truncated = truncateRunes(m.payload, budget)
                let risk = atRiskRequired(m.payload, truncated, required)
                var head = ""
                if (risk.size > 0) {
                    head = "REQ:" + joinNames(risk) + " "
                }
                "[" + m.from + "->" + m.to + "] " + m.intent + ": " + head + truncated
            case Structured =>
                m.from + "|" + m.to + "|" + m.intent + "|" + m.payload
        }
    }

    /**
     * Cheapest rendering that fits `tokensLeft`, preferring lossless.
     *
     * The fixed 40-character budget ignores how much context is actually left,
     * so a session with plenty of headroom still truncates. Here the lossless
     * form is used whenever it fits; otherwise the truncation budget is chosen
     * by binary-searching the largest prefix whose cost still fits, with the
     * required-name header kept outside that budget.
     *
     * `tokensLeft <= 0` means "unknown": fall back to the lossless choice so the
     * caller never gets a silently over-budget message.
     */
    public func chooseWithin(m: AgentMsg, required: ArrayList<String>, tokensLeft: Int64): CodecChoice {
        let lossless = this.chooseLossless(m, required)
        if (tokensLeft <= 0 || lossless.cost <= tokensLeft) {
            return lossless
        }
        let n = Int64(m.payload.toRuneArray().size)
        var lo: Int64 = 1
        var hi: Int64 = n
        var bestBudget: Int64 = 0
        while (lo <= hi) {
            let mid = (lo + hi) / 2
            let cost = estimateTokens(this.encodeWithBudget(m, MsgForm.Summary, required, mid))
            if (cost <= tokensLeft) {
                bestBudget = mid
                lo = mid + 1
            } else {
                hi = mid - 1
            }
        }
        if (bestBudget <= 0) {
            bestBudget = 1
        }
        let text = this.encodeWithBudget(m, MsgForm.Summary, required, bestBudget)
        return CodecChoice(text, estimateTokens(text), MsgForm.Summary)
    }

    /** Estimated token cost of a message under a given form. */
    public func cost(m: AgentMsg, form: MsgForm): Int64 {
        return estimateTokens(this.encode(m, form))
    }

    public func costRequired(m: AgentMsg, form: MsgForm, required: ArrayList<String>): Int64 {
        return estimateTokens(this.encodeRequired(m, form, required))
    }

    /**
     * Pick the cheapest form that keeps every required name.
     *
     * Candidates are ordered lossless-first (Structured, Natural, Summary) so
     * that an equal-cost tie never trades information for nothing. Summary is
     * excluded when there is no required contract, because then truncation can
     * only lose data. If the payload itself is missing a required name, no form
     * can satisfy the contract; the codec must not truncate further, so it
     * falls back to the cheaper of Structured/Natural and lets verification
     * report the real, upstream fault.
     */
    public func chooseRequired(m: AgentMsg, required: ArrayList<String>): CodecChoice {
        return this.chooseCandidate(m, required, false)
    }

    /**
     * Cheapest form that also keeps the message *readable as a whole*.
     *
     * The required-name contract is necessary but not sufficient when the next
     * hop is a language model: a truncated payload with a `REQ:` header still
     * contains every required name, yet a model reading it cannot tell which
     * values were cut. Measured on Qwen2.5-7B, the truncating form caused 14/30
     * false rejections downstream even though the names were present
     * (docs/18 §10). So when the consumer is a model rather than a mechanical
     * substring check, the caller asks for the lossless subset.
     */
    public func chooseLossless(m: AgentMsg, required: ArrayList<String>): CodecChoice {
        return this.chooseCandidate(m, required, true)
    }

    private func chooseCandidate(m: AgentMsg, required: ArrayList<String>, losslessOnly: Bool): CodecChoice {
        let forms = [MsgForm.Structured, MsgForm.Natural, MsgForm.Summary]
        let costs = ArrayList<Int64>()
        let eligible = ArrayList<Bool>()
        let texts = ArrayList<String>()
        var i: Int64 = 0
        while (i < forms.size) {
            let text = this.encodeRequired(m, forms[i], required)
            var ok = true
            for (r in required) {
                if (!text.contains(r)) {
                    ok = false
                }
            }
            let isSummary = match (forms[i]) {
                case Summary => true
                case _ => false
            }
            if (isSummary && (required.size == 0 || losslessOnly)) {
                ok = false
            }
            costs.add(estimateTokens(text))
            eligible.add(ok)
            texts.add(text)
            i += 1
        }
        var pick = pickCheapest(costs, eligible)
        if (pick < 0) {
            // Contract unsatisfiable (missing upstream data): do not truncate.
            pick = 0
            if (costs[1] < costs[0]) {
                pick = 1
            }
        }
        return CodecChoice(texts[pick], costs[pick], forms[pick])
    }
}
