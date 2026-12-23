# Method B & Tier 3 Fallback Protocol (Incomplete History / No Python)

Use this protocol when:
- The user chooses **Option B** ("Start now with available history"), OR
- The environment cannot execute `ices_engine.py` (**Tier 3**) and no `ices_bundle.json` was supplied.

---

## Core Rules
- **Never apply 33% to search hits** or present search results as representative of the whole year.
- **Memory alone does not count as retrieved conversations.** Always separate originals, excerpts, summaries, and memory in the appendix.
- **Empty results cannot establish inactivity.** Missing evidence cannot establish failure.

## 4-Step Systematic Search Procedure

1. **Cover time before topics.**
   - Search each month in two windows: **days 1–16** and **days 17 through month end**, up to the cutoff date.
   - Start without topic filters so work, AI, and prominent projects do not crowd out personal life, failures, and abandoned efforts.
   - Check ordinary chats and project chats separately where supported.
   - Subdivide crowded, truncated, or empty windows and revisit window boundaries. Keep undated material separate.
2. **Fix the sample before interpretation.**
   - Deduplicate by platform + conversation ID (or timestamp + topic). Flag uncertain matches.
   - Group related fragments into dated **episodes** (count episodes separately from chats).
   - Aim for up to **6 distinct days per half-month**, 1 task/episode per day, filling shortages within the quarter and documenting substitutions.
   - Freeze this sample list before writing hypotheses.
3. **Trace change & attribution.**
   - Read available originals rather than stopping at snippets. Revisit threads to see what the user tried, corrected, rejected, abandoned, or reported later.
   - Check counterexamples and independent records (Gmail and Google Calendar if the user said yes to each, notes: `S0` and `S2` item 4 of `SKILL.md`).
   - Log extra follow-up searches separately and keep them out of sample frequency estimates. Count each event once.
4. **Check split-half robustness.**
   - Split the date-sorted episodes into alternating groups (`A`: odd positions, `B`: even positions) spanning the year.
   - Note which practiced/aspired patterns recur in both halves vs. which hinge on a single period, long summary, or single source.

## Report Delivery in Tier 3 (Without `ices_engine.py`)
- Follow the exact same `S3` interactive check gate (`Experience` 2-sentence trial + candidate review, including negative/self-undermining expertise on both sides) and **wait for user response**.
- Produce a **private, self-contained HTML report** with inline CSS only (zero external `<script>`, `<link>`, fonts, or CDN Mermaid) delivered as a file or privately in chat.
- If a visual aids insight, render clean inline SVG or clean HTML tables, and optionally place copyable Mermaid inside `<details><pre>...</pre></details>`.
- Write each option by `SKILL.md` Step 4.1b (if-then, first action and repeated action, seed scene, the two separate scales, what a miss means). Print the open sentence *"If I do this, I can no longer say ______ about myself."* in each option and under the closing proposal for the user to finish, with endings only from their own words.
- After the user's reply, take the second look of `SKILL.md` Step 4.0 (retrieve the whole conversation of each hinge session), and print up to three `key_findings` between the opening scene and the recommended move, each resting on two dated scenes or on one figure counted over everything retrieved.
- In the Appendix, explicitly list: time windows searched, empty/truncated windows, deduplication notes, episode counts, split-half check results, and separate counts of originals vs. excerpts vs. summaries vs. memory.
