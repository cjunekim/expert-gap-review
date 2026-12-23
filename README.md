# expert-gap-review · Year in Review (ICES v1.3.4)

English · [한국어](README.ko.md)

A year-in-review skill that looks through your records of the year for two people: **the expert you were actually becoming** and **the expert you wanted to become**. It sets them side by side and shows where they met and where they came apart. Works with **Claude, ChatGPT and Gemini**.

- **A value-neutral view of expertise.** It covers growth, and it also covers what we get good at without meaning to: procrastination, avoidance, rationalizing, productive procrastination (polishing side tasks), and taking on obligations nobody needed. It looks for both kinds in what you practiced *and* in what you wanted.
- **A deterministic engine, with the judgment left to the conversation.** `scripts/ices_engine.py` parses the `.zip` files, draws a stratified sample, tracks what was read in full, looks up every quote in the conversation it comes from, checks for names you want kept out, and builds the HTML report. The AI does the interpreting, checks its reading with you before writing anything, and helps you design one thing to try.
- **Nothing else to install, and a report that is one file.** The engine is a single Python file that uses only the standard library. The report opens without an internet connection and loads nothing from outside: every figure is inline SVG, and the diagrams come with copyable Mermaid source for Obsidian or Markdown. This is about the engine and the report, not your records: the AI service you use does read those ([what it reads](#before-you-run-it)).

See what you get: download [`examples/demo_report_2026.html`](examples/demo_report_2026.html) and open it in a browser. It was built from the made-up conversations in `examples/`.

---

## Install (Claude Code)

Clone the repository into your personal skills folder:

```bash
git clone https://github.com/cjunekim/expert-gap-review ~/.claude/skills/expert-gap-review
```

Start a new session or run `/reload-skills`, then type `/expert-gap-review` or *"Let's do my year in review."* The engine needs Python 3.9 or later and nothing else.

**Codex CLI and Gemini CLI:** clone it into that tool's own skills folder instead (for Gemini CLI, `~/.gemini/skills/expert-gap-review`).

---

## Install (Claude, ChatGPT and Gemini in the browser)

All three take a skill as one `.zip` file in the same format.

**1. Download [`expert-gap-review.zip`](https://github.com/cjunekim/expert-gap-review/releases/latest/download/expert-gap-review.zip).** Don't unzip it. (Some browsers, such as Safari, unzip downloads by themselves. If yours did, zip the `expert-gap-review` folder again.) GitHub's **Code → Download ZIP** is the whole repository and isn't meant for uploading.

**2. Upload it.**

| Service | Where |
|---|---|
| **Claude** | **Plugins → Add → Upload plugin** (**Customize → Skills** if your sidebar still says Customize) |
| **ChatGPT** | **Plugins → Skills → Add → Upload from your computer**. ChatGPT scans the file before you can use it. |
| **Gemini** | On [gemini.google.com](https://gemini.google.com), **Customize → Skills → Create → Upload**. If it refuses the `.zip`, choose the unzipped folder instead. |

**3. Start.** Open a new chat and type *"Let's do my year in review."* To review a particular year, name it: *"my 2025 year in review."*

Menu names were checked in December 2026.

### If you can't upload skills

Not every account can (OpenAI's help page, for one, lists skills for Business, Enterprise, Healthcare and Edu). The review also runs without an install. Unzip the file from step 1 and use what is inside:

- **Any of the three:** start a new chat, attach `SKILL.md`, `scripts/ices_engine.py` and, if you want, your export `.zip`, and type *"Follow SKILL.md and run my year in review."*
- **ChatGPT custom GPT or Project:** upload `SKILL.md` and `scripts/ices_engine.py` as files, turn on **Code Interpreter**, and write this in the instructions: *"Open SKILL.md with Python, read all of it, and follow it."* (A custom GPT's instructions hold 8,000 characters, and `SKILL.md` is longer.)
- **Gemini Gem:** use `SKILL.md` as the instructions and attach `scripts/ices_engine.py`.

### If the chat can't run Python, or your export is too large

Make a small bundle on your computer first. Then upload only `ices_bundle.json` and `SKILL.md`:

```bash
python scripts/ices_engine.py prepare takeout.zip --out ices_bundle.json --tz America/New_York --max-sample 20
```

Replace `America/New_York` with your own time zone. Without `--tz` the engine assumes `Asia/Seoul`.

---

## Full export or quick start

The review begins by asking how you want to work.
- **A. Use a full data export (`.zip`), recommended.** Upload the `.zip` from Claude, ChatGPT or Gemini (Google Takeout) without unzipping it. You can add exports from several services together. *(Step-by-step instructions: [`references/export-guide.md`](references/export-guide.md))*
- **B. Start now with the history at hand.** No export: the AI uses the search and history features of the service you are in. Whatever it could not see is listed in the report.
- **C. Leave the AI conversations out.** The review rests on your mail, calendar, notes or other files.
- **Whichever you choose, it asks whether to include Gmail and Google Calendar.** Each is your choice, and it reads only what you say yes to. Uploading an export or having a service connected doesn't count as a yes. Leave out one or both and the review still goes ahead. If the AI can't reach them, it asks you to open your calendar (and your sent mail, if you like) and name one to three things for each month.

---

## Before you run it

- **Your records go to the AI service.** The review is done by the service you run it in (Claude, ChatGPT or Gemini), so the sampled conversations, and the mail and calendar if you include them, are sent there to be read. This is also true in Claude Code and other command-line tools: the engine runs on your computer, but the model does not.
- **An uploaded export goes there whole.** If you attach an export `.zip` to a chat, the service receives all of it, not only the sample. To send less, run [`prepare`](#if-the-chat-cant-run-python-or-your-export-is-too-large) on your computer and upload only the bundle. It holds the full text of the sampled conversations, and the titles and dates of the others from the year.
- **The output holds real names and quotes.** That goes for the state file (`ices_state.json`), the scene file (`episodes.jsonl`), `report_ir.json` and the HTML report. The report is written for you alone. To share it, ask for people to be called by their roles, and pass the names to `--redact` when building: if any of them is still in the text, the engine refuses to build the report.
- **A year can hold painful things.** The skill is told not to analyze self-harm, abuse, illness or loss as "expertise", to ask before any of it appears in the report, and to stop the review if you may be in danger. An AI can still get this wrong. You can leave a period or a topic out by saying so at the start.
- **Don't commit the output.** `.gitignore` keeps it out if you run the review inside this folder, but not if you run it somewhere else.

---

## Languages

The review talks to you in your language and writes the report in it. The engine's own labels (section titles, badges) come in English and Korean; a report in any other language keeps them in English.

---

## Try the engine in a minute

```bash
# 1) Inspect the three made-up exports that come with the skill (unzipped folders)
python scripts/ices_engine.py inspect \
  examples/demo_chatgpt_export \
  examples/demo_claude_export \
  examples/demo_gemini_takeout \
  --cutoff 2026-12-20 --tz UTC

# 2) Run all 40 unit, integration and end-to-end tests
python tests/test_ices_engine.py
```

---

## What's in the package

```text
expert-gap-review/
├── SKILL.md                       # Core instructions for all three platforms (works on its own)
├── README.md                      # Installation and quick start
├── README.ko.md                   # The same in Korean
├── LICENSE                        # Personal and Nonprofit Use License
├── .github/workflows/release.yml # Builds the zip and publishes a release
├── .gitignore                     # Keeps review output and raw exports out of commits
├── scripts/
│   └── ices_engine.py             # Single-file engine, standard library only (v1.3.4)
├── references/
│   ├── export-guide.md            # How to export your data from Gemini, ChatGPT and Claude
│   ├── fallback-method-b.md       # Procedure when there is no export or no code execution
│   └── schemas.md                 # Format of episodes.jsonl, report_ir.json and custom_visuals
├── examples/
│   ├── demo_chatgpt_export/       # Made-up ChatGPT export (unzipped folder)
│   ├── demo_claude_export/        # Made-up Claude export (with projects.json)
│   ├── demo_gemini_takeout/       # Made-up Gemini Takeout export
│   └── demo_report_2026.html      # Report built by the engine from the three exports above
└── tests/
    └── test_ices_engine.py        # 40 automated tests
```

---

## Author

I am Changjune Kim, author of 『함께 자라기』 and 『야생 학습』. We become experts at whatever we repeat, but we rarely ask what we are becoming experts at. I built this skill to set the expert you were actually becoming next to the expert you wanted to become, using your records of the year, and to show where the two met and where they came apart. Quotes from your AI conversations are checked against the original conversation when you review from a data export, and the skill asks you before it writes the report.

The principle behind this skill is discussed in the Walk & Talk episode "Intelligence Augmentation" (in Korean):
https://contents.premium.naver.com/cjunekim/growtogether/contents/260125195731333xq

Walk & Talk is the 「함께 자라기」 Naver Premium Contents channel (in Korean):
https://contents.premium.naver.com/cjunekim/growtogether

## License

Personal and Nonprofit Use License. Any individual may download, install, use and modify this skill for any purpose, including study, hobbies and their own work or job. Nonprofit educational and research institutions and noncommercial study groups may use and modify it internally for noncommercial purposes and install it for their own members. Selling it, including it in a paid product, service, course or training, running it for others as a service, deploying it across a for-profit organization (installing it for multiple employees or building it into an internal tool), and any other redistribution need prior written permission from the copyright holder. An employee using it for their own work counts as personal use.

The copyright holder claims no rights in what you create by running the skill (scene files, analyses, review reports), including any templates that appear in it, so you may use and share that freely. The license gives no rights in other people's material, such as quotations in your output.

The [`LICENSE`](LICENSE) text governs, not this summary. Send requests for permission to the contact listed there.

---

## Changelog

### v1.3.4 (2026-12-23)
- **Gmail and Google Calendar are read only after you say yes, each on its own.** With an export attached, the skill used to announce what it would read and begin with the calendar without waiting. On the other routes, not refusing counted as agreeing. Now the conversations are read straight away, and your mail and calendar wait for your answer.
- If you leave them out, it doesn't ask again, and the review goes ahead without them.

### v1.3.3 (2026-12-23)
- Added the Author and Walk & Talk sections to `README.md` and `README.ko.md`.

### v1.3.2 (2026-12-23)
Fixes from a review of the whole project before publication.
- **Any year.** The review covers the year you name, or the current year from July on and the previous year before that. A school or fiscal year works too. Titles, the timeline, the view of one year later and file names follow the period. In `report_ir.json`, `end_of_2027_conditional` is now `one_year_later_conditional`; files with the old key still build.
- **Quotes are looked up.** The engine compares every quote from an AI conversation with that conversation and stops at one that is not there. Where it cannot compare, the report says so. Before, the report called its quotes verified without checking them.
- **The name check no longer passes in silence.** A `--redact` list that is missing, empty or holds a one-letter name stops the build. Names with an apostrophe, and names in conversation titles, are found.
- **Painful experiences** (self-harm, abuse, illness, loss) are not analyzed as expertise, and appear only if you want them to.
- **Google Takeout pages (HTML) in more languages.** Dates written the British, German, French, Spanish, Japanese and other ways are read. Records whose date is still unclear are counted and reported.
- **Files that cannot be used stop the command.** `prepare` and `catalogue` used to answer "ok" to a missing or damaged export.
- **Reading several conversations at once** no longer loses progress or damages the state file.
- The steps for a custom GPT are corrected: `SKILL.md` is too long for its instructions.
- 40 tests, up from 32.

### v1.3.1 (2026-12-23)
- The question every option answers now says what the change is for: *"What is the smallest behavioral change that would force me to reconsider who I am and leave me with a better self-image?"* The rules for choosing an option already worked this way and are unchanged.

### v1.3.0 (2026-12-22)
The review now reads records outside the AI conversations, so that it looks back on the whole year.
- Whichever route you choose (A, B or C), it draws on this year's Gmail and Google Calendar. From the calendar it reads every entry in the period; from mail, the list of what you sent and the threads around scenes found in the conversations.
- If the AI can't read the two services, it asks you directly instead of skipping them silently: open your calendar and sent mail, and name one to three things for each month.
- What comes from there is also recorded as dated scenes (`source`: `calendar`, `mail`, `user_account`, `other_record`, plus a `source_note` saying how it is known). The engine doesn't ask for a sampled conversation behind such a scene, and the report shows its source.
- A calendar entry is a plan, not proof that something happened, and a mail someone else wrote is that person's words. The number of entries or mails is never used as a measure of you.
- After a trial with real Gmail and Google Calendar data (2026-12-22), the way they are read was refined. The calendar is fetched two or three months at a time and kept as one line per entry (date, time, title, who made it). Where a weekly entry goes missing or a stretch is empty, the mail of those days is read. Replies to mail you sent to many people are listed too. Entries and mails created by a booking page, and runs of mail with one subject sent within minutes, are counted separately.
- The package no longer contains `.zip` files (2026-12-22). The skill upload page rejects them ("Zip cannot contain nested zip files"), so the three exports in `examples/` are now unzipped folders. The engine reads a folder exactly as it reads a `.zip`. A test checks that the package holds no archives.
- The skill was renamed from `year-in-review-ices` to `expert-gap-review` (2026-12-22). What it does is unchanged.
- Prepared for publication (2026-12-23): `LICENSE` and `.gitignore` added; the README, the export guide and the demo are now in English, with a Korean README beside it, and the demo report is built from the demo exports themselves. The README now shows how to upload the skill to ChatGPT and Gemini as well as Claude, and each release carries a `.zip` ready to upload.
- 32 tests, up from 31.

### v1.2.1 (2026-12-22)
Fixes from the first real run that went all the way from the check message to the report.
- A request written in the first person may be a test prompt or a sample task. Before it is recorded as a wish or as life outside work, the session around it is read.
- It now says what "read from beginning to end" means for an agent's session log. What the user typed while the agent was working is kept separately in such logs, and it is included when reading and counting.
- Before anything is counted, what to count is fixed first: which sessions, and what qualifies as a message the user typed.
- Scenes are recorded in the user's language. If the reply to the check message comes in another language, they are rewritten in that language before the report is built.
- A blank line in the opening scene or in the life-outside-work text starts a new paragraph. The wording on the report's closing card was made more polite in Korean.
- 31 tests, up from 30.

### v1.2.0 (2026-12-21)
The skill's purpose now states that people should come away inspired by something in their own year they had not seen before, and the steps leading there were reworked.
- The check message asks what was unexpected and what matters most now. That answer becomes the center of the report. A candidate with a good side and a bad side carries both readings. The question about hiding names is gone; it is asked only when you say you will share the report.
- What you say in reply to the check goes into the findings and options whole, marked as your words. The report adds no causes to it, and closes with a question instead of "this report does not judge."
- After your reply, and before writing, the records are read once more: the one or two sessions your reply points to, from beginning to end. Counting happens at most once.
- Findings (`key_findings`, at most three) now have a place between the opening scene and the recommended move. Each rests on two dated scenes or on one figure counted over the whole record. The opening scene can set two scenes side by side (`paired_scene_id`).
- The rule for recommending changed. It recommends the option that answers what you said matters most, that you have done before, and whose situation keeps coming up. Dropped: the test that a single act must contradict your own words, the rule that endings could be suggested only after passing that test, and the ranking by least effort. The two scales (does your self-image improve, can you keep it up) are still judged separately.
- The report uses real names, and quotes you and the records in the language they were written in. Its language follows your reply to the check message.
- The year narrative describes what changed instead of listing events, and the 2027 view is a scene from your life rather than a log.
- Each scene card is printed once and linked to afterwards. Empty tables and figures are left out.
- A `report_ir.json` in the v1.1.0 format still builds. 30 tests, up from 25.

### v1.1.0 (2026-12-21)
Reworked "one thing to do next time."
- Each option is one plan of the form "when this happens, I do this." The situation is one that actually appears in the records, and the action is something to do, not something to avoid.
- The first occurrence and the repeated action are written separately. The first is chosen to shake how you see yourself; the repeated one is chosen so that you can keep it up.
- What the act says about you and what it asks of you each time are written separately. The first is filled only with your own words, and the report never fills in the blank in "If I do this, I can no longer say ______ about myself."
- It also records a scene where you already did something similar, and what a single miss does *not* mean.
- The recommended option is the least demanding one among those that meet both conditions: big enough to shake how you see yourself, small enough to repeat.
- The engine refuses to build a report that lacks these fields. The format of `options[]` in `report_ir.json` changed, so files written for v1.0.0 do not build (see `references/schemas.md`).
- The check message now shows one scene with two possible readings first, and the candidate names after it, one line each. It also asks once what mattered this year that the records don't show.
- One question was added to the check message: if the records show a striking pattern that isn't a candidate, and they can't tell whether it is your ordinary way or a burden, it is shown with its figure and you are asked which it is. One at most.
- An option can rest on life outside work alone (`non_work_life` in `linked_ids`).
- The recommended move is previewed right under the opening scene. The evidence and the other options stay below.
- "Three" was dropped from the heading of the options section, since there may be two or one.
- After "First time only," one line explains why that part is done only once.
- 25 tests, up from 18.
