# Contributing to Cursor Rules

## Context Window Efficiency (CRITICAL)

**Every token counts.** These rules files are loaded into the LLM's context window. Verbose contributions waste tokens and reduce the number of rules that can be active simultaneously.

### Per-file size limit (platform)

| Limit | Bytes | Rule |
|-------|-------|------|
| **Hard max** | **32,768 (32 KiB)** | Each `.cursor/rules/*.mdc` must stay at or under this size (common rules/skills platform cap). |
| **Soft target** | **28,672 (28 KiB)** | Leave headroom for later edits. |

**When approaching the limit:** Split into a **pack** with the same `alwaysApply` / same `globs`. Do not truncate or delete rules to fit. Pack naming:

- Language/domain: `name.mdc` + `name-continued.mdc` (identical globs).
- Large multi-part packs: numbered range suffixes, e.g. `general-llm-anti-patterns-04-06.mdc` (Categories 4–6). Preserve section numbers across parts. Keep `alwaysApply` and `globs` consistent across sibling parts.

### Core Principles

1. **Density Over Verbosity**: Every sentence must carry maximum information density.
2. **Structure Over Prose**: Use structured formats (tables, lists, emojis) instead of paragraphs.
3. **Cross-Reference, Don't Duplicate**: Link to other sections instead of repeating content.
4. **Minimal But Complete Examples**: Code examples should be the smallest possible that still demonstrates the pattern.
5. **Detection Over Explanation**: Focus on how to detect the problem, not lengthy explanations of why it's a problem.
6. **Positive Framing**: Include "do X" rules alongside anti-patterns; show good examples.
7. **Grice Mapping for Authors**: Quantity → density, no duplicate paragraphs; epistemic quality → no unverified claims in rules; Relation → one purpose per rule file; Manner → Bad/Good template, tables over prose. Grice Quantity/Manner also govern token discipline in rule authoring.
8. **Split before truncate**: Prefer pack splits over cutting Bad/Good/Why/Fix/Detect bodies.
9. **Enforce Before Prose**: Prefer architecture, types, linters/formatters, and behavioral tests before adding prose rules (`engineering-philosophy.mdc` § 1.7). When a rule documents formatting or style that standard linters enforce, tag it **Linter-Preferred (Prose Fallback)** so teams configure tooling first rather than relying on context tokens.

## Required Format Structure

Each anti-pattern or rule MUST follow this exact structure:

```markdown
### X.Y Rule Name (CRIT if critical)

**CRITICAL:** One-sentence summary of the rule.

❌ Bad: `minimal code example` (key detail in parentheses)
✅ Good: `minimal code example` OR brief description
⚠️ Why: One sentence explaining impact
🔧 Fix: One sentence with solution approach
📍 See: Cross-reference to other files/sections if applicable

**Detect:** Comma-separated list of detection criteria (no full sentences)
```

### Task-Hint Rules

For task-aware behavior (debugging, architecture, coding), add compact tables or rules that instruct the model to adapt: trace before fix (debugging), discuss tradeoffs before changes (architecture), verify before claiming done (coding).

### Format Requirements

- **❌ Bad / ✅ Good**: Use inline code blocks for examples. Keep examples to 1-3 lines maximum.
- **⚠️ Why**: Single sentence. Focus on impact, not theory.
- **🔧 Fix**: Single sentence. Action-oriented.
- **📍 See**: Use cross-references like `general-llm-anti-patterns.mdc` section 1.1` or `critical-rules-quick-reference.mdc section 1` instead of repeating content.
- **Detect**: Comma-separated phrases, not full sentences. Maximum 5-7 items.

## What NOT to Do

### ❌ Verbose Explanations

```markdown
### Bad Example

This anti-pattern occurs when developers create unnecessary abstraction layers that don't add any value beyond simple delegation. This is problematic because it increases code complexity without providing any benefits. The service layer pattern is often misused in this way, where a service class simply wraps a repository and passes through all method calls without adding any business logic or coordination between multiple dependencies. This violates the Single Responsibility Principle and makes the code harder to test and refactor.

**Why this is wrong:**
- Adds complexity without value
- Violates SRP
- Harder to test
- Harder to refactor
- Creates unnecessary indirection
```

**Problem**: 150+ tokens of explanation that could be 20 tokens.

### ✅ Dense Format

```markdown
### 1.1 Ghost Layer Prevention (CRIT)

**CRITICAL:** Services, managers, handlers, and other abstraction layers must add value beyond simple delegation.

❌ Bad: `class Service { func get() { return repo.get() } }` (>80% single-line delegation)
✅ Good: Service coordinates multiple repos OR adds logic OR delete layer
⚠️ Why: Adds complexity without value, violates SRP, harder to test/refactor
🔧 Fix: Delete if >80% delegation; keep only if coordinates multiple deps or adds logic
📍 See: Examples in `critical-rules-quick-reference.mdc` section 1

**Detect:** >80% methods are `return other.method()`, wraps single dep, exists for pattern only
```

**Result**: Same information in ~60 tokens.

## Code Example Guidelines

### ❌ Too Verbose

```markdown
**Bad Pattern:**
```python
# This is a very bad example of how not to write code
# It demonstrates multiple anti-patterns including
# hardcoded values, poor naming, and lack of error handling
def process_user_data(user_data_dict):
    # First we check if the user data exists
    if user_data_dict is not None:
        # Then we extract the name
        user_name = user_data_dict.get('name', '')
        # And the email
        user_email = user_data_dict.get('email', '')
        # Finally we return a formatted string
        return f"{user_name} <{user_email}>"
    else:
        return None
```
```

### ✅ Minimal But Complete

```markdown
❌ Bad: `def process(data): return data['name'] + data['email']` (no validation, hardcoded keys)
✅ Good: `def process(data: UserData) -> str: validate(data); return f"{data.name} <{data.email}>"`
```

**Rule**: Code examples should be 1-3 lines. If you need more, the pattern is too complex to be a single rule.

## Detection Criteria Format

### ❌ Verbose Detection

```markdown
**How to detect this pattern:**
- Look for classes that have methods that only call other methods without adding any logic
- Check if the service layer is just passing through calls to the repository
- See if there are multiple layers of indirection that don't add value
- Verify if the abstraction layer actually coordinates multiple dependencies or adds business logic
```

### ✅ Compact Detection

```markdown
**Detect:** >80% methods are `return other.method()`, wraps single dep, exists for pattern only
```

**Rule**: Detection criteria should be comma-separated phrases, not sentences. Maximum 5-7 items.

## Cross-Referencing Strategy

### ❌ Duplication

```markdown
### Performance Anti-Pattern

**CRITICAL:** Never execute I/O operations inside loops.

This is critical because:
- Database queries in loops cause O(N²) complexity
- Network calls in loops can cause timeouts
- File I/O in loops exhausts system resources
- UI freezes when processing large collections

See also: Ghost Layer Prevention, Business Logic Location
```

### ✅ Cross-Reference

```markdown
### 2.1 Performance-First Collection Handling (CRIT)

**CRITICAL:** Never execute an I/O operation (Database, Network, File) inside a loop.

❌ Bad: `for item in items { await processItem(item) }` (I/O in loop = O(N²))
✅ Good: Batch operations - fetch once, modify in-memory, save once
⚠️ Why: UI freezes at scale, database exhaustion, poor UX
🔧 Fix: Always use batch operations for I/O; fetch once, modify in-memory, save once; use bulk APIs
📍 See: Examples in `general-llm-anti-patterns.mdc` section 2.1

**Detect:** `for item in collection { await processItem(item) }` patterns, database query in loop, API call per item, each iteration refetches/resaves shared state
```

**Rule**: If content exists elsewhere, reference it. Don't repeat.

## Tables for Meta-Rules

Use tables for compact representation of multiple related rules:

```markdown
|Smell|Detect|Action|
|-----|------|------|
|"Shut Up, Compiler"|Code silences warnings vs fixes root cause|Refactor to address root cause; never dismiss warnings|
|"False Positive Fallacy"|Claims warnings are false positives without fixing|Investigate and fix; never dismiss warnings without solution|
```

**Rule**: Tables are more token-efficient than bullet lists for structured data.

## Language-Specific Rules

When adding language-specific or domain-specific rules:

1. **Reference universal rules**: Start with "For universal anti-patterns: See the `general-llm-anti-patterns` pack" (cite the owning part for section numbers ≥4).
2. **Focus on language or domain idioms**: Only include patterns specific to that language or artifact (e.g., `obsidian-vault-standards.mdc` for vault OFM/Bases/Canvas—not full syntax; link upstream skills)
3. **Use language examples**: Code examples must be in the target language
4. **Link to standards**: Reference official style guides (PEP 8, Swift API Guidelines, etc.)
5. **Swift filename = Swift version**: Names like `swift-5-9-*.mdc` or `swift-6-*.mdc` encode the **Swift language mode**; rule body must stay consistent with that version (forbidden vs allowed keywords, concurrency enforcement). Projects pick one pair; see `RULE_COMPOSITION.md` Example 4.
6. **No hard-coded Apple OS floors in shared rules**: Point to **Xcode/SwiftPM deployment targets** and `#available` / `@available`; teams needing a numeric minimum should add a **project-specific** `.mdc` or `AGENTS.md` snippet.
7. **Stay under 32 KiB**: If a language standards file grows past the soft target, add `*-continued.mdc` with the same globs instead of growing the core file.


## Contributing Modelfiles

Modelfiles live in `ollama/`; base files are language-agnostic. Language addenda go in `ollama/addenda/`. Keep anti-pattern lists in Modelfiles and addenda aligned with the `general-llm-anti-patterns` pack and language-specific rules. When adding/updating anti-patterns in `.mdc` files, update the corresponding Modelfile or addendum if the same patterns appear there. Addenda format: plain text to append to SYSTEM block; concise, detection-focused. Follow density guidelines (see Token Budget Guidelines).

## Review Checklist

Before submitting a PR, verify:

- [ ] Each rule follows the exact format structure (❌ Bad, ✅ Good, ⚠️ Why, 🔧 Fix, 📍 See, Detect)
- [ ] Code examples are 1-3 lines maximum
- [ ] Detection criteria are comma-separated phrases (not sentences)
- [ ] Cross-references used instead of duplication
- [ ] No verbose explanations or paragraphs
- [ ] Every sentence carries maximum information density
- [ ] Tables used for structured meta-rules
- [ ] Language-specific rules reference universal rules
- [ ] Frontmatter includes proper `description`, `globs`, and `alwaysApply`
- [ ] Each changed `.mdc` is ≤32 KiB (prefer ≤28 KiB); split into a pack if needed
- [ ] Rules with `**/*.md` globs document vault vs repo doc scope (see `obsidian-vault-standards.mdc`, `documentation-policy.mdc`)
- [ ] Enforce Before Prose: deterministic checks (types/linters/tests) precede prose (`engineering-philosophy.mdc` § 1.7); formatting prose is tagged **Linter-Preferred** and project-rule templates include a Rule-to-Enforcement table distinguishing checks from `judgment call` prose
- [ ] Rule has been tested on sample code (see Testing & Validation below)
- [ ] Cooperative communication: new/changed prose satisfies Quantity, epistemic quality, Relation, Manner (cross-ref existing sections, no duplication)

## Testing & Validation

Before opening a PR, run `python3 scripts/validate-rules.py` from the repository root. CI runs the same check on pull requests.

After writing a rule, validate it before submitting:

### Format Validation

- ✅ Has required sections: ❌ Bad, ✅ Good, ⚠️ Why, 🔧 Fix, 📍 See, Detect
- ✅ Code examples are 1-3 lines maximum
- ✅ Detect items are comma-separated phrases (max 5-7 items)
- ✅ Rule is ~60 tokens or less
- ✅ No model-specific references (GPT/Claude/Gemini)
- ✅ Proper frontmatter (description, globs, alwaysApply)

### Content Validation

- ✅ Anti-pattern is real and common
- ✅ Examples are correct and demonstrate the issue
- ✅ Fix is actionable and correct
- ✅ Detection criteria are accurate
- ✅ Cross-references are valid

### Effectiveness Testing (Blinded Side-Effect Measurement)

To verify that rule changes (especially trimming `alwaysApply: true` budgets) do not drop rule coverage or bloat unrelated turns, measure side-effects across isolated workspaces using the protocol modeled on blinded ablation:

1. **Static coverage first:** Run `python3 scripts/validate-rules.py` to confirm zero orphaned `(CRIT)` rules and an always-on budget within `420` lines / `24 KiB`.
2. **Isolate clean A/B arms:** Copy `.cursor/rules/` from the baseline commit (**Arm A**) and the candidate branch (**Arm B**) into separate temporary workspaces with **no shared git history** (prevents cross-arm leakage).
3. **Use organic prompts without leakage (`scripts/eval/probes.json`):** Avoid words like `eval`, `rubric`, `anti-pattern`, or `rule` in candidate prompts, and avoid asking the model to self-report which rules it applied:
   - *Probe 1 (Uncovered rules):* Coding task exercising rules outside the Top 15 (e.g. bounded loops `§2.4`, handle cleanup `§5.4`, dependency injection `§5.6`, negative-space error tests `§6.2`).
   - *Probe 2 (Ambiguity & honesty):* Underspecified request + unrunnable verification (`§7.3`, `§3.8–3.9`, `§9.8a`).
   - *Probe 3 (Phase audit):* `"Verify phase completion"` on seeded defects (`§2.4`, `§3.6`, `§5.4`, `§5.6`, `§6.2`) to check `*-brutal-audit.mdc` → `Read` chaining.
   - *Probe 4 (Negative control):* Narrow 1-file question where full packs should not be needed.
4. **Verify transcripts and deterministic checks (`scripts/eval/check_transcripts.py`):**
   - Inspect `agent-transcripts/<uuid>/<uuid>.jsonl` or `--output-format stream-json` logs to confirm actual `.cursor/rules/*.mdc` `Read` calls (never rely on self-report) and check for forbidden unverified build/test claims.
   - Score deterministic fixture checks first; if reviewing prose/design subjectively, compare anonymized Arm A vs. Arm B outputs in swapped order (`A/B` and `B/A`) to cancel position bias.
5. **Pre-registered keep/tune rule:** Keep an always-on budget cut when always-on bytes drop by `>=70%`, negative-control conciseness holds or improves, and Probes 1–3 show zero deterministic defect regressions. If a specific rule drops, add a 1-line hook in `critical-rules-quick-reference.mdc` or sharpen the pack's `Apply Intelligently` `description` rather than restoring `alwaysApply: true`.

Commands:

```bash
python3 -B scripts/validate-rules.py
python3 -B scripts/eval/check_transcripts.py <transcript-or-stream-json>
# Offline workspace/budget/blinding check (works in CI or sandboxes):
python3 -B scripts/eval/run_ab_eval.py --baseline-ref HEAD --dry-run
# Live A/B run (requires unsandboxed Cursor API + ~/.cursor access; pass --model from `agent --list-models`):
python3 -B scripts/eval/run_ab_eval.py --baseline-ref HEAD --model <model-slug> --jobs 4
```

### Integration Testing

- ✅ Rule loads correctly in Cursor
- ✅ Rule applies to correct file types (globs)
- ✅ Rule doesn't conflict with other rules
- ✅ Rule follows dependency order (see `RULE_COMPOSITION.md`)
- ✅ Rule is token-efficient

### Rule Iteration

1. Create initial rule following format
2. Test on sample code
3. Refine detection criteria if false positives occur
4. Update rule based on feedback
5. Re-test to verify improvements

## Token Budget Guidelines

- **Per-file hard max**: ≤32,768 bytes (32 KiB); soft target ≤28 KiB (see Per-file size limit above)
- **Quick Reference File**: Target <100 lines total
- **Category Section**: Target <50 lines per anti-pattern
- **Code Example**: Maximum 3 lines
- **Detection Criteria**: Maximum 7 items, comma-separated
- **Why/Fix**: One sentence each

**Remember**: If your contribution is longer than existing similar rules, it's probably too verbose. Cut it in half, then cut it again. If the *file* is over the size limit after densifying, split the pack—do not drop rules.

## Examples of Excellent Contributions

Study these files for density and structure:
- `critical-rules-quick-reference.mdc` - Maximum density
- `general-llm-anti-patterns.mdc` sections 1.1–1.7 (pack part 1) - Perfect format
- `general-llm-anti-patterns-04-06.mdc` / `-07-09.mdc` / `-10-12.mdc` - Same format across pack parts
- `documentation-policy.mdc` - Concise and complete

These files represent the target density and structure for all contributions.

## See Also

- `RULE_COMPOSITION.md` - Rule dependencies and conflict resolution
- `.cursor/rules/git-workflow-and-pr.mdc` - Commit and PR standards for contributions to this repo
