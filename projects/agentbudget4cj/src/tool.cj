package agentbudget4cj

import std.collection.*

public struct ToolSpec {
    public let name: String
    public let oneLine: String
    public let paramNames: Array<String>
    public let fullSchema: String

    // Cached normalised forms.
    //
    // The lexical scorer runs on every agent step against an immutable pool, so
    // lower-casing the same three strings on each call is pure waste. Caching
    // them here is what makes the per-step selection cost acceptable; the
    // remaining work is then only the query itself.
    private let nameLower: String
    private let descLower: String
    private let paramLower: String

    // Scoring-only keywords (e.g. Chinese terms for an English description).
    //
    // Deliberately excluded from `oneLine`, `paramNames` and `fullSchema`: the
    // rendered context and every token cost stay exactly as before, so all the
    // English experiments remain comparable. Only the lexical matcher sees it.
    private let keywordsLower: String

    public init(name: String, oneLine: String, paramNames: Array<String>, fullSchema: String,
        keywords: String) {
        this.name = name
        this.oneLine = oneLine
        this.paramNames = paramNames
        this.fullSchema = fullSchema
        this.nameLower = name.toAsciiLower()
        this.descLower = oneLine.toAsciiLower()
        this.keywordsLower = keywords.toAsciiLower()
        let sb = StringBuilder()
        for (p in paramNames) {
            sb.append(" ")
            sb.append(p.toAsciiLower())
        }
        this.paramLower = sb.toString()
    }

    /**
     * Four-argument form for callers with no extra keywords.
     *
     * Cangjie has no default parameter values, so this overload keeps every
     * existing construction site (tests, benchmarks) unchanged.
     */
    public init(name: String, oneLine: String, paramNames: Array<String>, fullSchema: String) {
        this.name = name
        this.oneLine = oneLine
        this.paramNames = paramNames
        this.fullSchema = fullSchema
        this.nameLower = name.toAsciiLower()
        this.descLower = oneLine.toAsciiLower()
        this.keywordsLower = ""
        let sb = StringBuilder()
        for (p in paramNames) {
            sb.append(" ")
            sb.append(p.toAsciiLower())
        }
        this.paramLower = sb.toString()
    }

    public func getParamLower(): String {
        return this.paramLower
    }

    public func getKeywordsLower(): String {
        return this.keywordsLower
    }

    public func getNameLower(): String {
        return this.nameLower
    }

    public func getDescLower(): String {
        return this.descLower
    }

    public func summaryTokens(): Int64 {
        var params = ""
        for (p in this.paramNames) {
            params += p + ","
        }
        return estimateTokens(this.name + " " + this.oneLine + " " + params)
    }

    public func fullTokens(): Int64 {
        return estimateTokens(this.fullSchema)
    }

    public func compressionRatio(): Float64 {
        let f = this.fullTokens()
        if (f <= 0) {
            return 1.0
        }
        return Float64(this.summaryTokens()) / Float64(f)
    }
}

// Stopwords are dropped, and repeated words are counted once.
//
// Measured motivation: the first version scored every occurrence of every query
// word. In "search my contact list for the person from the vendor" the word
// "the" appears twice, so any tool whose description merely contains "the"
// collected +6 and outranked the correct `contact.lookup`. That single artefact
// accounted for the *entire* accuracy loss of the compressed arm -- which is
// why retrieval has to be normalised before compression is blamed for it.
func isStopword(w: String): Bool {
    match (w) {
        case "the" => true
        case "a" => true
        case "an" => true
        case "and" => true
        case "for" => true
        case "from" => true
        case "with" => true
        case "about" => true
        case "that" => true
        case "this" => true
        case "my" => true
        case "me" => true
        case "to" => true
        case "of" => true
        case "in" => true
        case "on" => true
        case "at" => true
        case "is" => true
        case "it" => true
        case "up" => true
        case "get" => true
        case "look" => true
        case "please" => true
        case "next" => true
        case "last" => true
        case _ => false
    }
}

func normalizeQueryWords(qLower: String): ArrayList<String> {
    let seen = HashSet<String>()
    let words = ArrayList<String>()
    for (w in qLower.split(" ")) {
        if (w.size >= 2 && !isStopword(w) && !seen.contains(w)) {
            seen.add(w)
            words.add(w)
        }
    }
    return words
}

public class ToolPool {
    private let tools: ArrayList<ToolSpec>

    // Error-injection state for the error-propagation study. Zero means the
    // pool behaves exactly as before, which is what the shipped scheduler and
    // every pre-existing experiment rely on.
    private var noisePct: Int64 = 0
    private var noiseSeed: Int64 = 0

    public init() {
        this.tools = ArrayList<ToolSpec>()
    }

    /**
     * Inject a deterministic +/- pct percent error into every retrieval score.
     *
     * Applied inside `scorePrepared` so that the score-driven k (via
     * `scoreAll`) and the actual schema selection (via
     * `selectTopKPrepared`) see the same noisy scores. Perturbing either
     * caller separately would let k and the selected set disagree.
     */
    public func setNoise(pct: Int64, seed: Int64): Unit {
        var p = pct
        if (p < 0) {
            p = 0
        }
        if (p > 100) {
            p = 100
        }
        this.noisePct = p
        this.noiseSeed = seed
    }

    public func getNoisePct(): Int64 {
        return this.noisePct
    }

    public func getNoiseSeed(): Int64 {
        return this.noiseSeed
    }

    // Semantic scores supplied by the driver (docs/22). Index-aligned with the
    // pool; weight 0 means "not in use", which is the historical path.
    private var semWeight: Int64 = 0
    private var semScores: ArrayList<Int64> = ArrayList<Int64>()
    // When on, semantics are only blended for weak lexical evidence (top <= 4).
    // Strong lexical evidence is precise and should not be diluted.
    private var semAdaptive: Bool = false

    // Rank fusion (docs/23): keep k from the lexical distribution, but order
    // candidates by the fused lexical+semantic RANK. Score blending flattened
    // the distribution and inflated k; rank fusion cannot do that.
    private var rrfOn: Bool = false

    public func setRankFusion(on: Bool): Unit {
        this.rrfOn = on
    }

    public func setSemanticAdaptive(on: Bool): Unit {
        this.semAdaptive = on
    }

    public func setSemantic(weight: Int64, scores: ArrayList<Int64>): Unit {
        var w = weight
        if (w < 0) {
            w = 0
        }
        if (w > 100) {
            w = 100
        }
        this.semWeight = w
        this.semScores = scores
    }

    public func getSemWeight(): Int64 {
        return this.semWeight
    }

    // Opt-in tie-breaking (policy flag `tie`). Off by default so historical
    // results keep their exact pool-order behaviour.
    private var tieBreak: Bool = false

    public func setTieBreak(on: Bool): Unit {
        this.tieBreak = on
    }

    public func getTieBreak(): Bool {
        return this.tieBreak
    }

    public func add(t: ToolSpec): Unit {
        this.tools.add(t)
    }

    public func size(): Int64 {
        return this.tools.size
    }

    public func all(): ArrayList<ToolSpec> {
        return this.tools
    }

    // Baseline S1: advertise every tool, as an eager MCP client does.
    public func eagerSchemas(): String {
        let sb = StringBuilder()
        for (t in this.tools) {
            sb.append(t.fullSchema)
        }
        return sb.toString()
    }

    // Compact summary pool: names, one-line descriptions and parameter names.
    public func summaryPool(): String {
        let sb = StringBuilder()
        for (t in this.tools) {
            sb.append("- ")
            sb.append(t.name)
            sb.append(": ")
            sb.append(t.oneLine)
            for (p in t.paramNames) {
                sb.append(" ")
                sb.append(p)
            }
            sb.append("\n")
        }
        return sb.toString()
    }

    // Naive lexical relevance over an already-normalised query, optionally
    // blended with a driver-supplied semantic score for this tool.
    private func scorePrepared(t: ToolSpec, qLower: String, words: ArrayList<String>,
        idx: Int64): Int64 {
        var s: Int64 = 0
        if (qLower.contains(t.getNameLower())) {
            s += 10
        }
        for (word in words) {
            if (t.getDescLower().contains(word)) {
                s += 3
            }
            // Same weight as the description: a keyword is an alternative way
            // of naming the same capability, not weaker evidence.
            if (t.getKeywordsLower().contains(word)) {
                s += 3
            }
            if (t.getParamLower().contains(word)) {
                s += 1
            }
        }
        if (this.noisePct > 0 && s > 0) {
            // Keyed on the tool name and the query, not on the pool index: the
            // same tool keeps its error when the pool is truncated, and
            // different tasks get independent errors.
            s = jitter(t.getNameLower(), qLower, this.noiseSeed, 11, 12, s, this.noisePct)
        }
        return s
    }

    // Put both signals on a 0..100 scale before blending: lexical scores top
    // out around 10, semantic scores are already 0..100.
    private func blendSem(raw: Int64, idx: Int64, w: Int64): Int64 {
        if (w <= 0 || idx >= this.semScores.size) {
            return raw
        }
        var sem = this.semScores[idx]
        if (sem < 0) {
            sem = 0
        }
        if (sem > 100) {
            sem = 100
        }
        let lexScaled = raw * 10
        return ((100 - w) * lexScaled + w * sem) / 100
    }

    // Adaptive weight: strong lexical evidence means the query is unambiguous
    // and semantics only flatten the distribution (measured: k 1.73 -> 3.20 on
    // the baseline set). Weak evidence is where embeddings actually help.
    private func effectiveSemWeight(raws: ArrayList<Int64>): Int64 {
        if (this.semWeight <= 0) {
            return 0
        }
        if (!this.semAdaptive) {
            return this.semWeight
        }
        var top: Int64 = 0
        for (r in raws) {
            if (r > top) {
                top = r
            }
        }
        if (top <= 4) {
            return this.semWeight
        }
        return 0
    }

    // Top-k by lexical relevance, ties broken by pool order.
    // Partial selection: k linear scans, no sorted copy allocated.
    public func selectTopK(query: String, k: Int64): ArrayList<ToolSpec> {
        let qLower = query.toAsciiLower()
        let words = normalizeQueryWords(qLower)
        return this.selectTopKPrepared(qLower, words, k)
    }

    /**
     * Relevance score of every tool, in pool order.
     *
     * Exposed so a scheduling policy can reason about the SHAPE of the score
     * distribution rather than about how many tokens happen to be left. The
     * budget-driven adaptive rule was measured to be dominated by a fixed k
     * precisely because budget says nothing about whether retrieval is easy;
     * this is the signal that does.
     */
    public func scoreAll(query: String): ArrayList<Int64> {
        let qLower = query.toAsciiLower()
        let words = normalizeQueryWords(qLower)
        let raw = ArrayList<Int64>()
        var idx: Int64 = 0
        for (t in this.tools) {
            raw.add(this.scorePrepared(t, qLower, words, idx))
            idx += 1
        }
        let w = this.effectiveSemWeight(raw)
        if (w <= 0) {
            return raw
        }
        let scores = ArrayList<Int64>()
        var i: Int64 = 0
        while (i < raw.size) {
            scores.add(this.blendSem(raw[i], i, w))
            i += 1
        }
        return scores
    }

    public func selectTopKPrepared(qLower: String, words: ArrayList<String>, k: Int64): ArrayList<ToolSpec> {
        let picked = ArrayList<ToolSpec>()
        let n = this.tools.size
        if (k <= 0 || n == 0) {
            return picked
        }

        let raw = ArrayList<Int64>()
        var si: Int64 = 0
        for (t in this.tools) {
            raw.add(this.scorePrepared(t, qLower, words, si))
            si += 1
        }
        let w = this.effectiveSemWeight(raw)
        var scores = ArrayList<Int64>()
        var ci: Int64 = 0
        while (ci < raw.size) {
            scores.add(raw[ci])
            ci += 1
        }
        var lexTop: Int64 = 0
        for (r in raw) {
            if (r > lexTop) {
                lexTop = r
            }
        }
        // With no lexical signal at all the semantic ranking alone is arbitrary
        // for these tasks and measurably pushed the gold tool out of the top-5
        // (baseline 30 -> 29). Keep pool order in that case.
        if (this.rrfOn && this.semScores.size > 0 && lexTop > 0) {
            // Reciprocal-rank fusion over the two rankings. Ranks are 0-based;
            // 60 is the usual smoothing constant. Ties share the competition
            // rank (1 + number of strictly better tools). `raw` stays lexical so
            // the ranks are computed against the original scores.
            var fi: Int64 = 0
            while (fi < scores.size) {
                var lexBetter: Int64 = 0
                var semBetter: Int64 = 0
                var semI: Int64 = 0
                if (fi < this.semScores.size) {
                    semI = this.semScores[fi]
                }
                var j: Int64 = 0
                while (j < scores.size) {
                    if (raw[j] > raw[fi]) {
                        lexBetter += 1
                    }
                    var semJ: Int64 = 0
                    if (j < this.semScores.size) {
                        semJ = this.semScores[j]
                    }
                    if (semJ > semI) {
                        semBetter += 1
                    }
                    j += 1
                }
                // Scale to integers: 1/(60+r) * 1e6.
                scores[fi] = 1000000 / (60 + lexBetter + 1) + 1000000 / (60 + semBetter + 1)
                fi += 1
            }
        } else if (w > 0) {
            var bi: Int64 = 0
            while (bi < scores.size) {
                scores[bi] = this.blendSem(raw[bi], bi, w)
                bi += 1
            }
        }

        let used = ArrayList<Bool>()
        var i: Int64 = 0
        while (n > i) {
            used.add(false)
            i += 1
        }

        // Secondary keys for ties. With equal retrieval evidence, the cheaper
        // schema is the better scheduling choice: same expected relevance, less
        // context spent. Param/name evidence is still preferred first (it is
        // rarer, and only distinguishable when score noise has flattened the
        // scores). Pool order stays as the final deterministic fallback.
        let paramHits = ArrayList<Int64>()
        let nameHit = ArrayList<Int64>()
        let schemaTokens = ArrayList<Int64>()
        if (this.tieBreak) {
            for (t in this.tools) {
                var c: Int64 = 0
                for (w in words) {
                    if (t.getParamLower().contains(w)) {
                        c += 1
                    }
                }
                paramHits.add(c)
                var nh: Int64 = 0
                if (qLower.contains(t.getNameLower())) {
                    nh = 1
                }
                nameHit.add(nh)
                schemaTokens.add(t.fullTokens())
            }
        }

        var taken: Int64 = 0
        while (k > taken && n > taken) {
            var best: Int64 = -1
            var bestScore: Int64 = -1
            var bestParams: Int64 = -1
            var bestName: Int64 = -1
            var bestCost: Int64 = -1
            var j: Int64 = 0
            while (n > j) {
                if (!used[j]) {
                    var better = false
                    if (0 > best) {
                        better = true
                    } else if (scores[j] > bestScore) {
                        better = true
                    } else if (this.tieBreak && scores[j] == bestScore) {
                        if (paramHits[j] > bestParams) {
                            better = true
                        } else if (paramHits[j] == bestParams && nameHit[j] > bestName) {
                            better = true
                        } else if (scores[j] > 0 && paramHits[j] == bestParams &&
                            nameHit[j] == bestName && schemaTokens[j] < bestCost) {
                            // Only when there is positive evidence: with all-zero
                            // scores "cheapest" is arbitrary and measurably hurt
                            // the no-signal tasks (docs/21).
                            better = true
                        }
                    }
                    if (better) {
                        bestScore = scores[j]
                        best = j
                        if (this.tieBreak) {
                            bestParams = paramHits[j]
                            bestName = nameHit[j]
                            bestCost = schemaTokens[j]
                        }
                    }
                }
                j += 1
            }
            if (0 > best) {
                break
            }
            used[best] = true
            picked.add(this.tools[best])
            taken += 1
        }
        return picked
    }

    // Two-stage load: full schemas only for the selected tools.
    public func stagedSchemas(query: String, k: Int64): String {
        let qLower = query.toAsciiLower()
        let words = normalizeQueryWords(qLower)
        let sb = StringBuilder()
        sb.append(this.summaryPool())
        sb.append("\n")
        for (t in this.selectTopKPrepared(qLower, words, k)) {
            sb.append(t.fullSchema)
        }
        return sb.toString()
    }
}
