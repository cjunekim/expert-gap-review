# ICES Data Contracts (`episodes.jsonl`, `report_ir.json`, `--redact`)

All files must be UTF-8 encoded. `ices_engine.py build` runs `verify` fail-closed before rendering HTML; any schema violation returns exit code `2` with exact JSON paths.

---

## 1. `episodes.jsonl` (1 JSON object per line)

```json
{
  "scene_id": "E-20260314-01",
  "sample_id": "S-001",
  "source": "ai_chat (default when absent) | calendar | mail | user_account | other_record",
  "source_note": "Required unless source is ai_chat: how the scene is known, e.g. 'Google Calendar entry, read through the connector' or 'told by the user on <date> from their own calendar'",
  "date": "2026-03-14",
  "domain": "work | non_work | mixed",
  "attribution": {
    "who_proposed": "user | assistant | other_role",
    "who_acted": "user | other_role | none_observed",
    "user_response": "accepted | modified | rejected | avoided | unanswered"
  },
  "rehearsed_behavior": "Concrete observed action (including procrastination, avoidance, rationalization, over-optimization)",
  "observed_feedback": "Directly observed result or reaction in the record",
  "payoff_mechanism": "progress | relief_escape | control_illusion | conflict_avoidance | self_protection | enjoyment | social_approval | obligation_creation | unknown",
  "evidence_status": "observed_outcome | intention_only | analysis_request_only | unobserved_outcome",
  "quote_verified": "Short quote, word for word from the original, or null"
}
```

A scene read from an AI conversation points at its sampled conversation (`sample_id`). A scene from the user's calendar or mail, one the user told from their own records in this review (`user_account`), or one from notes and other files (`other_record`) carries `source` and `source_note` and needs no `sample_id` (`EPISODE_BAD_SOURCE`, `EPISODE_SOURCE_NOTE_MISSING`). The report prints the source beside the scene. A calendar entry alone is `intention_only`: it shows a plan, not that the thing happened.

The engine looks up every `quote_verified` of an `ai_chat` scene, and every `self_image.user_words` taken from such a scene, in the conversation it is said to come from (the inputs of the last `read`, or `--inputs`). A quote that is not there stops the build (`QUOTE_NOT_IN_CONVERSATION`). Capital letters, line breaks, curly or straight quote marks and Markdown emphasis make no difference; `…` may stand for words left out within one message. When the conversation cannot be opened the report is built with the warning `QUOTES_NOT_CHECKED` and says beside each quote that it was not compared. Quotes from a calendar, a mail or the user's own account are never compared by the engine.

## 2. `report_ir.json`

### Allowed Enums
- `valence` (required on BOTH `practiced_experts` and `aspired_experts`):  
  `beneficial` | `neutral` | `self_undermining` | `ambivalent`
- `evidence_basis` (`aspired_experts`):  
  `stated_at_time` | `inferred_from_tradeoff` | `confirmed_in_review` | `mixed`
- `relation` (`matrix_3x3`):  
  `aligned` | `partly_aligned` | `diverging` | `undermining` | `unrelated` | `insufficient`

### Required Structure
```json
{
  "language": "ko",
  "opening_scene": { "scene_id": "E-20260314-01", "narrative": "...", "paired_scene_id": null },
  "key_findings": [
    {
      "finding": "One sentence the user could not have said from memory",
      "scene_ids": ["E-20260314-01", "E-20260912-01"],
      "figure": null,
      "question": "The open question it leaves with the user, or null"
    }
  ],
  "practiced_experts": [
    {
      "id": "P1",
      "label": "Descriptive heading",
      "valence": "self_undermining",
      "one_line_summary": "...",
      "reinforcement_loop": {
        "cue": "...",
        "behavior": "...",
        "immediate_payoff": "...",
        "accumulated_skill": "..."
      },
      "scene_ids": ["E-20260314-01"],
      "counterexample": { "scene_id": "E-20260912-01", "note": "..." }
    }
  ],
  "aspired_experts": [
    {
      "id": "A1",
      "label": "Descriptive heading",
      "valence": "beneficial",
      "one_line_summary": "...",
      "evidence_basis": "stated_at_time",
      "scene_ids": ["E-20260912-01"],
      "competing_reading": "..."
    }
  ],
  "matrix_3x3": [
    {
      "practice_id": "P1",
      "aspiration_id": "A1",
      "relation": "undermining",
      "reason": "...",
      "limit": "..."
    }
  ],
  "custom_visuals": [],
  "non_work_life": {
    "summary": "...",
    "scene_ids": ["E-20261102-01"],
    "gap_note": "Required only when scene_ids is empty"
  },
  "year_narrative_draft": {
    "early": "...",
    "mid": "...",
    "late": "...",
    "labeled_as_draft": true
  },
  "options": [
    {
      "id": "O1",
      "heading_judgment": "Judgment at stake",
      "linked_ids": ["P1", "A1"],
      "scene_ids": ["E-20260314-01"],
      "why_care": "...",
      "next_time_move": {
        "trigger": "IF: a situation the dated scenes show arriving on its own",
        "observable_action": "THEN: what the user does each time it arrives (a doing, not a not-doing)",
        "first_action": "The first occurrence, done once, chosen to change the user's self-image for the better at once and by a lot",
        "before_after": "Before: ... / After: [hypothetical] ..."
      },
      "seed_scene": { "scene_id": "E-20260912-01", "note": "What the user did then that is this kind of act (scene_id null: say that none was found)" },
      "self_image": {
        "user_words": "Verbatim words of the user about themselves in this situation, or null",
        "source": "E-20260314-01 | review_reply | null",
        "candidate_endings": ["0-3 endings, in the report's language, that restate user_words where they fit the open sentence; [] otherwise"]
      },
      "sustainability": {
        "effort_at_cue": "What the act asks of the user in the state they are in when the cue arrives, from the scenes and from the user's own account",
        "occasions_in_record": "How often the cue arrived in what was read, with the limits of the sample"
      },
      "practice_mechanism": "...",
      "what_to_watch": {
        "early_sign": "...",
        "a_miss_means": "What one missed occasion does and does not show",
        "cannot_prove": "...",
        "stop_or_adjust_rule": "..."
      },
      "is_recommended": true,
      "tradeoff_vs_others": "..."
    }
  ],
  "one_year_later_conditional": {
    "labeled_hypothetical": true,
    "if_unchanged": "...",
    "if_changed": "...",
    "what_could_invalidate": "..."
  },
  "closing_proposal": {
    "return_to_opening_cue": "...",
    "first_person_draft": "...",
    "framed_as_proposal_not_commitment": true
  },
  "next_review_skill_note": null
}
```

### Rules Checked by the Engine (v1.3.3)
- Required non-empty strings: `next_time_move.first_action`, `what_to_watch.a_miss_means`, `sustainability.effort_at_cue`, `sustainability.occasions_in_record` (`OPTION_MOVE_FIELD`, `OPTION_WATCH_FIELD`, `OPTION_SUSTAIN_FIELD`).
- `seed_scene` is a required object: `scene_id` is an existing scene or `null`, `note` is required (`OPTION_SEED_MISSING`, `OPTION_SEED_NOTE`).
- `self_image` is a required object (`OPTION_SELF_IMAGE_MISSING`). With `user_words` (a string), `source` is `"review_reply"` or the `scene_id` of an existing scene (`OPTION_SELF_IMAGE_SOURCE`) and `candidate_endings` holds 0–3 strings (`OPTION_SELF_IMAGE_ENDINGS`). Without `user_words` (`null`), `source` is `null` and `candidate_endings` is `[]`; anything else is `OPTION_SELF_IMAGE_NOT_USERS`.
- The recommended option builds without a seed scene, with the warning `OPTION_REC_UNGROUNDED`; `tradeoff_vs_others` then says so. An option without candidate endings carries no warning: the blank of the open sentence is the user's.
- The engine prints the open sentence (*"If I do this, I can no longer say ______ about myself."* / *"이것을 하면 나는 더 이상 나에 대해 ______라고 말할 수 없다."*) in every option and under the closing proposal, and never fills the blank.
- `linked_ids` holds ids of practiced or aspired experts, the literal `"non_work_life"` for an option that stands on life outside work, or both (`OPTION_BAD_LINKS` otherwise).
- `opening_scene.paired_scene_id` is optional: `null`, or an existing scene other than `scene_id` (`OPENING_PAIR_SAME` otherwise); the engine prints its pill beside the opening scene's.
- `key_findings` is optional: a list of at most 3 objects (`FINDINGS_TYPE`, `FINDINGS_TOO_MANY`, `FINDING_TYPE`). Each has a non-empty `finding` (`FINDING_EMPTY`) and rests on at least two existing `scene_ids` or on a non-empty `figure` (`FINDING_NO_BASIS`); `question` is a non-empty string or `null` (`FINDING_QUESTION`). Its scenes are checked like every other citation.
- Under the opening scene the engine prints the key findings (anchor `findings`; nothing when there are none) and then the recommended option's move (anchor `first-move`): `heading_judgment`, `why_care`, the if-then, `first_action` and `stop_or_adjust_rule`.
- After each `first_action` the engine prints one fixed note: that part is done once and is meant to make the user's self-image significantly better at once, so that keeping the action up gets easier; from the second time on only `observable_action` repeats.
- Each scene's card is printed once, at the first place in reading order that cites it (anchor `card-<scene_id>`); later places link to it.
- A table or a figure with nothing in it is left out: the coverage table when the state file holds no per-source rows, the activity timeline when it has no counts to draw.
- `one_year_later_conditional` looks at the moment one year after the review period ends. The engine names that moment from the state's period (`End of 2027` for a review of 2026) and uses the same period for the title, the timeline and the default file name. The old key `end_of_2027_conditional` still builds (`LATER_MISSING`, `LATER_NOT_HYPOTHETICAL`, `LATER_FIELD`).
- A `report_ir.json` written for v1.0.0 lacks the option fields and does not build. One written for v1.1.0 builds unchanged: `key_findings` and `paired_scene_id` are optional.

## 3. Optional `custom_visuals[]` Specs
Only include entries that genuinely clarify an insight; otherwise set `"custom_visuals": []`.

- **`flow`**: `spec = { "nodes": [{"id":"n1","label":"..."}], "edges": [{"from":"n1","to":"n2","label":"..."}] }`
- **`quadrant_2x2`**: `spec = { "x_label":"...", "y_label":"...", "quadrants":{"tl":"...","tr":"...","bl":"...","br":"..."}, "points":[{"label":"...","x":80,"y":25}] }` (`x,y` in `0..100`)
- **`table`**: `spec = { "headers":["Col1","Col2"], "rows":[["a","b"]] }`

## 4. Redaction File (`--redact redact.json`)
Either a JSON object `{"Real Name": "role"}`, a JSON array `["Real Name", "Company"]`, or plain lines `Real Name=role`. The engine blocks building if any listed term appears (even with inserted whitespace) in `report_ir.json`, cited `episodes.jsonl` quotes, the title of a cited conversation, or the rendered HTML. Capital letters, curly or straight apostrophes and the way accents are stored make no difference. A list that does not exist, is empty, or holds a name of one letter also stops the build. If a title holds a name, give the scene a `source_note`: the report prints it in place of the title.
