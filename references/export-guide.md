# Exporting Your Full AI Conversation History (`.zip`)

This skill reads the `.zip` files you download from **Gemini, ChatGPT and Claude** as they are, **without unzipping them**. You can add files from several platforms together: each is counted and sampled separately. Images, audio and other binary files inside are skipped without being opened.

Menu names below were checked against each service's help pages in December 2026. If a menu has moved, follow the official page linked in each section.

---

## 1. Gemini (Google Takeout)

1. Go to [Google Takeout](https://takeout.google.com/) and click **Deselect all**.
2. Check **My Activity** only. *(Don't pick the item named "Gemini": it holds your Gems, not your chats.)*
3. Click **All activity data included** → **Deselect all** → check **Gemini Apps** only → **OK**.
4. Click **Multiple formats** and change the activity records to **JSON** (recommended). *(The engine also reads the default HTML in many languages, but dates written like 03/04/2026 can mean two different days and are left out. JSON has no such gaps.)*
5. Click **Next step** → **Create export**, then download the `.zip` from the link in the email.
   - If the export is split into `takeout-...-001.zip`, `002.zip` and so on, add them all at once. The engine merges the events and removes duplicates.
   - **Note:** Google Takeout stores single prompts without conversation IDs. The engine groups prompts from the same day that are no more than 30 minutes apart into an `estimated_session`, and states this limit in the report's appendix.

Official help: [Download your Gemini Apps data](https://support.google.com/gemini/answer/16920332)

## 2. ChatGPT

1. Open your profile menu in ChatGPT → **Settings**.
2. **Data controls** → under **Export data**, select **Export** → **Confirm export**.
3. Download the `.zip` from the link in the email or text message. *(It can take up to 7 days to arrive, and the link expires 24 hours after you receive it. Start early.)*
4. The engine follows `current_node` back through the `mapping` tree in the conversation JSON, so abandoned regenerated branches are left out. Whether a conversation had other branches is noted in its metadata.

This export is not available in ChatGPT Business or Enterprise workspaces.

Official help: [Exporting your ChatGPT history and data](https://help.openai.com/en/articles/7260999)

## 3. Claude

1. On the web or in Claude Desktop, open **Settings** → **Privacy**. *(The iPhone and Android apps can't run an export.)*
2. Click **Export data**.
3. Download the `.zip` from the link in the email. *(You need to be signed in. The link expires after 24 hours and may work only once.)*
4. The engine joins `conversations.json` with `projects.json` and counts ordinary chats (`ordinary`) and project chats (`project`) separately.

On a Team or Enterprise plan, an owner has to allow members to export their own data.

Official help: [Export your Claude data](https://support.claude.com/en/articles/9450526-export-your-claude-data)

---

## 4. When the `.zip` is too large to upload to a chat

Images and files you uploaded in the past can push the `.zip` past several hundred MB. Use whichever of these is easier.

### Option 1: Upload just the text file (no coding needed)
Open the `.zip` and take out only the conversation file. It is usually a few MB.
- ChatGPT: `conversations.json`
- Claude: `conversations.json` (add `projects.json` to keep project chats separate)
- Gemini: `My Activity/Gemini Apps/MyActivity.json` (or `.html`)

### Option 2: One command on your computer (`prepare`)
With Python 3.9 or later, this command writes an `ices_bundle.json` of a few hundred KB that holds the full text of a fixed-seed sample, and the titles and dates of the other conversations from the year. Upload that one file to Gemini, ChatGPT or Claude.

```bash
python scripts/ices_engine.py prepare my_export.zip --out ices_bundle.json --tz America/New_York --max-sample 20
```

The command reviews the current year from July on, and the previous year from January to June. To choose another one, add `--year 2025`, or a span such as `--start 2025-09-01 --end 2026-08-31`.

Replace `America/New_York` with your own time zone. Without `--tz` the engine assumes `Asia/Seoul`, and conversations held near midnight can land on the wrong day.
